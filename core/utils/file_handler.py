import os
import shutil
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files import File
from django.db.models import QuerySet
from django.utils import timezone

from django.contrib.auth.models import User

from core import models

import logging

from core.models import MardidUser

logger = logging.getLogger('mardid')


def get_current_working_path(dataset_id) -> Path:
    dataset = models.Datasets.objects.get(pk=dataset_id)

    datatype_output = dataset.directory
    output_path = Path(settings.MEDIA_OUT, dataset.mission.mission_path, datatype_output)
    return output_path


def get_archive_path(dataset_id) -> Path:
    dataset = models.Datasets.objects.get(pk=dataset_id)
    datatype_output = dataset.directory
    archive_path = Path(settings.MEDIA_OUT, dataset.mission.mission_path, "archive", datatype_output)
    return archive_path


def _get_dataset(user: User, dataset_id: int) -> models.Datasets:
    if user is None or not user.is_authenticated:
        raise PermissionError("Only authenticated users can upload files.")

    dataset = models.Datasets.objects.get(pk=dataset_id)

    return dataset

# Returns a list of files that are already tracked by the database for the given dataset.
def validate_files_by_name(user: User, dataset_id: int, files: list[str]) -> list[models.DataFiles]:
    dataset = _get_dataset(user, dataset_id)

    # Fetch all existing file names in the dataset in one query
    existing_file_names = set(dataset.files.filter(filename__in=files, is_archived=False))
    existing_files = list(existing_file_names)

    return existing_files if len(existing_files) > 0 else []

# Returns a list of files that are already tracked by the database for the given dataset.
def validate_files_by_id(user: User, dataset_id: int, files: list[int]) -> list[models.DataFiles]:
    dataset = _get_dataset(user, dataset_id)

    # Fetch all existing file names in the dataset in one query
    existing_file_names = set(dataset.files.filter(pk__in=files, is_archived=False))
    existing_files = list(existing_file_names)

    return existing_files if len(existing_files) > 0 else []

def save_files(user: User, dataset_id: int, files: list[File]) -> list[dict[str, str]]:

    if user is None or not user.is_authenticated:
        raise PermissionError("Only authenticated users can upload files.")

    if len(files) <= 0:
        return []

    dataset = models.Datasets.objects.get(pk=dataset_id)

    output_path = get_current_working_path(dataset.pk)
    if not os.path.exists(output_path):
        os.makedirs(output_path)
        logger.info(f"Directory created: {output_path}")
    else:
        logger.info(f"Directory already exists: {output_path}")

    upload_status: list = []
    for file in files:
        file_extension = os.path.splitext(file.name)[1][1:]
        try:
            file_type = models.FileTypes.objects.get(extension__iexact=file_extension.upper())

            file_path = os.path.join(output_path, file.name)
            with open(file_path, 'wb+') as destination:
                for chunk in file.chunks():
                    destination.write(chunk)

            m_user = MardidUser.from_django_user(user)
            models.DataFiles.objects.create(dataset=dataset, filename=file.name,
                                            file_type=file_type, submitted_by=m_user, is_archived=False)
        except models.FileTypes.DoesNotExist as ex:
            upload_status.append({'file': file.name, 'exception': ex})
            continue

    logger.info(f"Debug: {settings.DEBUG}")
    if settings.DEBUG:
        for status in upload_status:
            logger.debug(f"file: {status['file']} - exception: {status['exception']}")

    return upload_status


def archive_files(user: User, dataset_id: int, files: QuerySet[models.DataFiles], message: str):
    if user is None or not user.is_authenticated:
        raise PermissionError("Only authenticated users can upload files.")

    if message is None:
        raise ValidationError("A reason must be given for why files are being archived.")

    output_path = get_current_working_path(dataset_id)
    archive_path = get_archive_path(dataset_id)

    if not os.path.exists(archive_path):
        os.makedirs(archive_path)
        logger.info(f"Archive directory created: {archive_path}")

    m_user = MardidUser.from_django_user(user)
    for file in files:
        original_file_path = os.path.join(output_path, file.filename)
        if not os.path.exists(original_file_path):
            logger.warning(f"File not found: {original_file_path}")
            continue

        # Prepend timestamp to the file name
        archive_date = timezone.now()

        if file:
            file.is_archived = True
            file.archived_date = archive_date
            file.save()
            models.DataFileComments.objects.create(datafile=file, comment=message, author=m_user)

            logger.info(f"File record updated: {file.filename} marked as archived.")

        archived_file_path = os.path.join(archive_path, file.archived_filename)

        # Move the file to the archive directory
        shutil.move(original_file_path, archived_file_path)
        logger.info(f"File archived: {archived_file_path}")


def get_files_by_name(dataset_id: int, file_names: list[str]=None, archived:bool=False) -> QuerySet[models.DataFiles]:
    dataset = models.Datasets.objects.get(pk=dataset_id)
    if file_names:
        files = dataset.files.filter(filename__in=file_names, is_archived=archived)
    elif archived:
        files = dataset.archived_files
    else:
        files = dataset.current_files

    return files


def get_files_by_id(dataset_id: int, file_ids: list[int]=None, archived:bool=False) -> QuerySet[models.DataFiles]:
    if not file_ids:
        raise ValidationError("No files were selected for archiving. Please select files and try again.")

    dataset = models.Datasets.objects.get(pk=dataset_id)
    if 'all' not in file_ids:
        files = dataset.files.filter(pk__in=file_ids, is_archived=archived)
    elif archived:
        files= dataset.archived_files
    else:
        files = dataset.current_files

    return files


def archive_files_by_name(user: User, dataset_id: int, file_names: list[str]=None, message: str=None):
    files = get_files_by_name(dataset_id, file_names)
    archive_files(user, dataset_id, files, message)


def archive_files_by_id(user: User, dataset_id: int, file_ids: list, message: str):
    files = get_files_by_id(dataset_id, file_ids)
    archive_files(user, dataset_id, files, message)


def delete_files_by_name(user: User, dataset_id: int, file_names: list[str]=None, archived:bool=False):
    if user is None or not user.is_superuser:
        raise PermissionError("Only authenticated superusers can delete files.")

    files = get_files_by_name(dataset_id, file_names, archived)
    files.delete()


def delete_files_by_id(user: User, dataset_id: int, file_ids: list, archived:bool=False):
    if user is None or not user.is_superuser:
        raise PermissionError("Only authenticated superusers can delete files.")

    files = get_files_by_id(dataset_id, file_ids, archived)
    files.delete()
