import os
import shutil

from pathlib import Path
from unittest.mock import patch
from datetime import datetime

from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.contrib.auth.models import User, Group
from django.test import tag, RequestFactory, override_settings

from core import models
from core.models import MardidUser
from core.tests import core_factory_floor
from core.tests.core_factory_floor import MardidTestCase

from core.utils import file_handler
from core.utils.file_handler import get_archive_path

# When running unit tests we want to use a separate media output directory to avoid
# accidentally deleting or overwriting real files.
@override_settings(MEDIA_OUT='media/OUT')
@tag("file_handler")
class TestFileUpload(MardidTestCase):

    def setUp(self):
        self.factory = RequestFactory()
        self.user = User.objects.create_user(username='testuser', password='password')
        self.superuser = User.objects.create_superuser(username='admin', password='password')
        self.group = Group.objects.get_or_create(name='MarDID Maintainers')[0]
        self.user.groups.add(self.group)

    def test_authentication_fails(self):
        try:
            file_handler.save_files(user=None, dataset_id=-1, files=[])
        except PermissionError as ex:
            assert str(ex) == "Only authenticated users can upload files."
        else:
            assert False, "Expected PermissionError was not raised."

    def test_returns_without_files(self):
        try:
            file_handler.save_files(user=self.user, dataset_id=-1, files=[])
        except Exception as ex:
            assert False, f"Unexpected exception was raised: {ex}"

    @tag("test_os_patch_created_called")
    def tests_os_path_created_called(self):
        dataset = core_factory_floor.MissionDatasetFactory.create(datatype=models.DataTypes.objects.get(pk=1), directory=r"\test")

        output_path = Path(settings.MEDIA_OUT, dataset.get_dataset_root_path)

        mock_files: list[SimpleUploadedFile] = [
            SimpleUploadedFile("file1.txt", b"Content of file 1"),
            SimpleUploadedFile("file2.txt", b"Content of file 2"),
            SimpleUploadedFile("file3.txt", b"Content of file 3"),
        ]
        try:
            file_handler.save_files(user=self.user, dataset_id=dataset.pk, files=mock_files)
            assert os.path.exists(output_path), f"Output path was not created. {output_path}"

            # files should also now be tracked as part of the dataset
            dataset = models.Datasets.objects.get(pk=dataset.pk)
            assert dataset.files.count() == 3, "Files are not being tracked, but the should be"
        except Exception as ex:
            assert False, f"Unexpected exception was raised: {ex}"
        finally:
            if os.path.exists(output_path):
                shutil.rmtree(output_path)

    def test_file_validation_by_name(self):
        dataset = core_factory_floor.MissionDatasetFactory.create(datatype=models.DataTypes.objects.get(pk=1), directory=r"\test")

        mock_files = [
            SimpleUploadedFile("file1.txt", b"Content of file 1"),
            SimpleUploadedFile("file2.txt", b"Content of file 2"),
            SimpleUploadedFile("file3.txt", b"Content of file 3"),
        ]
        file_names = [f.name for f in mock_files]
        # First upload should succeed
        existing_files = file_handler.validate_files_by_name(user=self.user, dataset_id=dataset.pk, files=file_names)
        assert len(existing_files) <= 0, "Expected no existing files on first validation."

        # Simulate saving the files to the dataset
        for file in mock_files:
            m_user = MardidUser.from_django_user(self.user)
            models.DataFiles.objects.create(dataset=dataset, filename=file.name,
                                            file_type=models.FileTypes.objects.first(), submitted_by=m_user,
                                            is_archived=False)

        # Second upload with the same files should fail
        existing_files = file_handler.validate_files_by_name(user=self.user, dataset_id=dataset.pk, files=file_names)
        self.assertIsNotNone(existing_files, "Expected existing files on second validation.")

    def test_file_validation_by_id(self):
        dataset = core_factory_floor.MissionDatasetFactory.create(datatype=models.DataTypes.objects.get(pk=1), directory=r"\test")

        mock_files = [
            SimpleUploadedFile("file1.txt", b"Content of file 1"),
            SimpleUploadedFile("file2.txt", b"Content of file 2"),
            SimpleUploadedFile("file3.txt", b"Content of file 3"),
        ]

        file_ids: list[int] = []
        # Simulate saving the files to the dataset
        for file in mock_files:
            m_user = MardidUser.from_django_user(self.user)
            fid = models.DataFiles.objects.create(dataset=dataset, filename=file.name,
                                            file_type=models.FileTypes.objects.first(), submitted_by=m_user,
                                            is_archived=False)
            file_ids.append(fid.pk)

        # Second upload with the same files should fail
        existing_files = file_handler.validate_files_by_id(user=self.user, dataset_id=dataset.pk, files=file_ids)
        self.assertIsNotNone(existing_files, "Expected existing files on second validation.")

    @tag('test_file_validation_should_not_return_archived_files')
    def test_file_validation_should_not_return_archived_files(self):
        dataset = core_factory_floor.MissionDatasetFactory(datatype=models.DataTypes.objects.get(pk=1), directory=r"\test")

        mock_file = SimpleUploadedFile("file1.txt", b"Content of file 1")

        # Simulate saving the file to the dataset
        m_user = MardidUser.from_django_user(self.user)
        data_file = models.DataFiles.objects.create(dataset=dataset, filename=mock_file.name,
                                            file_type=models.FileTypes.objects.first(), submitted_by=m_user,
                                            is_archived=False)

        file_names = [mock_file.name]
        # Validate the file exists
        existing_files = file_handler.validate_files_by_name(user=self.user, dataset_id=dataset.pk, files=file_names)
        self.assertIsNotNone(existing_files, "Expected existing files on validation.")

        # Mark the file as archived
        data_file.is_archived = True
        data_file.save()

        # Validate the file is no longer returned by validation
        existing_files = file_handler.validate_files_by_name(user=self.user, dataset_id=dataset.pk, files=file_names)
        assert len(existing_files) <= 0, "Expected no existing files on first validation."

    @tag('test_archive_files_success')
    def test_archive_files_success(self):
        dataset = core_factory_floor.MissionDatasetFactory.create(datatype=models.DataTypes.objects.get(pk=1), directory=r"\test")

        output_path = Path(settings.MEDIA_OUT, dataset.directory)

        try:
            mock_files = [
                SimpleUploadedFile("file1.txt", b"Content of file 1"),
                SimpleUploadedFile("file2.txt", b"Content of file 2"),
                SimpleUploadedFile("file3.txt", b"Content of file 3"),
            ]

            file_handler.save_files(user=self.user, dataset_id=dataset.pk, files=mock_files)
            assert os.path.exists(output_path), f"Output path was not created: {output_path}"

            new_mock_files = [
                SimpleUploadedFile("file1.txt", b"Content of new file 1"),
            ]

            file_handler.archive_files_by_name(user=self.user, dataset_id=dataset.pk,
                                      file_names=[file.name for file in new_mock_files],
                                      message="Archiving for test")
            archived_file = dataset.files.filter(is_archived=True)
            assert archived_file.exists(), "Expected file to be archived."

            #when archived, archived files should have their archived_date set to the current date and time
            archived_file = archived_file.first()

            assert archived_file.archived_date is not None, "Expected archived_date to be set for archived file."

            file_handler.save_files(user=self.user, dataset_id=dataset.pk, files=new_mock_files)
        except Exception as ex:
            assert False, f"Unexpected exception was raised: {ex}"
        finally:
            if os.path.exists(output_path):
                shutil.rmtree(output_path)

    @tag("test_delete_files")
    def test_delete_files(self):
        # if user is superuser and no files are selected for a provided dataset, all files in the
        # dataset should be deleted
        dataset = core_factory_floor.MissionDatasetFactory.create(datatype=models.DataTypes.objects.get(pk=1), directory=r"\test")

        output_path = Path(settings.MEDIA_OUT, dataset.directory)

        try:
            file_names = ["file1.txt","file2.txt","file3.txt",]
            mock_files = [SimpleUploadedFile(fn, b"Content of file " + str(index).encode()) for index, fn in enumerate(file_names, start=1)]

            file_handler.save_files(user=self.superuser, dataset_id=dataset.pk, files=mock_files)
            assert os.path.exists(output_path), f"Output path was not created: {output_path}"

            for file in mock_files:
                file_path = os.path.join(output_path, file.name)
                assert os.path.exists(file_path), f"Expected file to exist before deletion: {file_path}"

            file_handler.delete_files_by_name(user=self.superuser, dataset_id=dataset.pk, file_names=file_names)

            for file in mock_files:
                file_path = os.path.join(output_path, file.name)
                assert not os.path.exists(file_path), f"Expected file to not exist after deletion: {file_path}"

            # this should also remove the file tracking from the database
            dataset = models.Datasets.objects.get(pk=dataset.pk)
            assert dataset.files.count() == 0, "Files are still being tracked in the database"
        except Exception as ex:
            assert False, f"Unexpected exception was raised: {ex}"
        finally:
            if os.path.exists(output_path):
                shutil.rmtree(output_path)


    @tag("test_delete_archived_files")
    @patch('core.utils.file_handler.timezone.now')
    def test_delete_archived_files(self, mock_now):
        expected_datetime = datetime(2026, 5, 8, 10, 30, 0)
        mock_now.return_value = expected_datetime
        # if user is superuser and no files are selected for a provided dataset, all archived files in the
        # dataset should be deleted
        dataset = core_factory_floor.MissionDatasetFactory.create(datatype=models.DataTypes.objects.get(pk=1), directory=r'\test')

        output_path = Path(settings.MEDIA_OUT, dataset.mission.mission_path)

        try:
            file_names = ["file1.txt","file2.txt","file3.txt",]
            mock_files = [SimpleUploadedFile(fn, b"Content of file " + str(index).encode()) for index, fn in enumerate(file_names, start=1)]

            file_handler.save_files(user=self.superuser, dataset_id=dataset.pk, files=mock_files)

            dataset_path = Path(output_path, dataset.directory)
            assert os.path.exists(dataset_path), f"Output path was not created: {dataset_path}"

            # simulate the files being archived
            file_handler.archive_files_by_name(user=self.superuser, dataset_id=dataset.pk, file_names=file_names, message="Archiving for test")

            dataset_archive_path = get_archive_path(dataset.pk)
            assert os.path.exists(dataset_archive_path), f"Archive path was not created: {dataset_archive_path}"

            archive_prefix = expected_datetime.strftime("%Y%m%d%H%M%S")
            for file in mock_files:
                file_path = os.path.join(get_archive_path(dataset.pk), f'{archive_prefix}_{file.name}')
                assert os.path.exists(file_path), f"Expected file to exist before deletion: {file_path}"

            file_handler.delete_files_by_name(user=self.superuser, dataset_id=dataset.pk, file_names=file_names, archived=True)

            for file in mock_files:
                file_path = os.path.join(get_archive_path(dataset.pk), f'{archive_prefix}_{file.name}')
                assert not os.path.exists(file_path), f"Expected file should not exist after deletion: {file_path}"

            # this should also remove the file tracking from the database
            dataset = models.Datasets.objects.get(pk=dataset.pk)
            assert dataset.files.count() == 0, "Files are still being tracked in the database"
        except Exception as ex:
            assert False, f"Unexpected exception was raised: {ex}"
        finally:
            if os.path.exists(output_path):
                shutil.rmtree(output_path)
