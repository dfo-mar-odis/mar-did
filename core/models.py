from io import BytesIO
from pathlib import Path

from django.conf import settings
from django.core.files import File
from django.db import models
from django.utils.translation import gettext as _


from django.contrib.auth import get_user_model
from django.db import models


# ========== Default database application models  ========= #


class GroupProfiles(models.Model):
    group = models.OneToOneField('auth.Group', on_delete=models.CASCADE, related_name='profile')
    description = models.TextField(_("Description"), blank=True, null=True)

    def __str__(self):
        return f"{self.group.name} - {self.description or _('No description')}"

    class Meta:
        db_table = 'md_lu_group_profiles'


class FieldInstructions(models.Model):
    form_name = models.CharField(max_length=100)
    field_name = models.CharField(max_length=100)
    instructions_en = models.TextField()
    instructions_fr = models.TextField(blank=True)

    class Meta:
        db_table = "md_field_instructions"
        unique_together = ("form_name", "field_name")


# ========== Core database models ========= #

class MardidUser(models.Model):

    # for now we're only using django authentication, in the future we'll have to map users to OAuth2
    PROVIDER_CHOICES = [
        ("django", "Django Auth"),
        # ("oauth2", "OAuth2"),
    ]

    provider = models.CharField(max_length=20, choices=PROVIDER_CHOICES)
    provider_user_id = models.CharField(max_length=255)   # stable user identifier from provider
    username = models.CharField(max_length=150, unique=True)
    email = models.EmailField(null=True, blank=True)
    display_name = models.CharField(max_length=255, null=True, blank=True)

    class Meta:
        db_table = "md_lu_users"
        unique_together = ("provider", "provider_user_id")

    def __str__(self):
        return self.username

    def get_auth_user(self):
        return get_user_model().objects.using("default").get(pk=self.provider_user_id)

    @classmethod
    def from_django_user(cls, user):
        user = cls.objects.get_or_create(
            provider="django",
            provider_user_id=str(user.pk),
            defaults={
                "username": user.username,
                "email": user.email,
                "display_name": user.get_full_name() or user.username,
            },
        )[0]

        return user


# MEDS uses a list of country codes that I think are from ICES
# https://www.ncbi.nlm.nih.gov/books/NBK7249/table/appd.T1/ dumped to mardid/fixtures/init_countries.json
class Countries(models.Model):
    id = models.AutoField(primary_key=True, db_column='country_seq')
    name = models.CharField(verbose_name=_("Name"), max_length=45, db_column='name')
    short_name = models.CharField(verbose_name=_("Short Name"), max_length=2, help_text=_("2-character country code"),
                                  db_column='short_name')
    code = models.IntegerField(verbose_name=_("Code"), blank=True, null=True, help_text=_("2-digit country code"),
                               db_column='code')

    class Meta:
        db_table = 'md_lu_countries'
        ordering = ['name']

    def __str__(self):
        return self.name


class DatasetStatus(models.Model):
    name = models.CharField(verbose_name=_("Name"), max_length=20, unique=True, db_column='name')
    description = models.CharField(verbose_name=_("Description"), max_length=255, blank=True, null=True,
                                   db_column='description')

    class Meta:
        db_table = 'md_lu_dataset_status'
        ordering = ['name']

    def __str__(self):
        return f'{self.name} - {self.description}'

    @property
    def get_button_colour(self):
        name = self.name.upper()
        if name == 'EXPECTED':
            return 'btn-danger'
        elif name == 'LAB':
            return 'btn-outline-danger'
        elif name == 'SUBMITTED':
            return 'btn-warning'
        elif name == 'RECEIVED':
            return 'btn-outline-warning'
        elif name == 'COMPLETE':
            return 'btn-success'

        return 'btn-outline-dark'


class DataTypes(models.Model):
    name = models.CharField(verbose_name=_("Name"), max_length=25, unique=True, db_column='name')
    description = models.CharField(verbose_name=_("Description"), blank=True, null=True, max_length=255,
                                   db_column='description')

    legacy = models.BooleanField(verbose_name=_("Legacy Code"), default=True, db_column='legacy')


    def __str__(self):
        return f'{self.name} - {self.description}'

    class Meta:
        db_table = 'md_lu_dataset_types'
        ordering = ['name']


class FileTypes(models.Model):
    extension = models.CharField(verbose_name=_("Extension"), max_length=25, db_column='extension')
    description = models.CharField(verbose_name=_("Description"), max_length=255, db_column='description')

    def __str__(self):
        return f'{self.extension} - {self.description}'

    class Meta:
        db_table = 'md_lu_file_types'
        ordering = ['extension']


class Organizations(models.Model):
    name = models.CharField(verbose_name=_("Name"), db_column='name', max_length=50, unique=True)
    acronym = models.CharField(verbose_name=_("Acronym"), db_column='acronym', blank=True, null=True, max_length=25)
    code = models.IntegerField(verbose_name=_("Code"), db_column='code', blank=True, null=True)
    description = models.CharField(verbose_name=_("Description"), db_column='description', blank=True, null=True,
                                   max_length=255)
    country = models.ForeignKey(Countries, verbose_name=_("Country"), db_column='country_seq',
                                related_name="organizations", on_delete=models.PROTECT)

    legacy = models.BooleanField(verbose_name=_("Legacy Code"), default=True, db_column='legacy')

    def __str__(self):
        return f'{self.name} - {self.description}'

    class Meta:
        db_table = 'md_lu_organizations'
        ordering = ['name']


class Participants(models.Model):
    id = models.AutoField(primary_key=True, db_column='participant_seq')

    last_name = models.CharField(verbose_name=_("Last Name"), max_length=50, db_column='last_name')
    first_name = models.CharField(verbose_name=_("First Name"), max_length=50, db_column='first_name')

    legacy = models.BooleanField(verbose_name=_("Legacy Code"), default=True, db_column='legacy')

    class Meta:
        db_table = 'md_lu_participants'
        ordering = ['last_name', 'first_name']

    def __str__(self):
        return f"{self.last_name}, {self.first_name}"


def get_default_platform_country():
    country, created = Countries.objects.get_or_create(name='UNKNOWN', short_name='00')
    return country.pk


class Platforms(models.Model):
    id = models.AutoField(primary_key=True, db_column='platform_seq')

    # The description of the platform, for example the name of the vessel, or another
    # meaningful collection method (ie glider) of the data.
    name = models.CharField(verbose_name=_("Name"), max_length=100, db_column='name',
                            help_text=_("Platform name or description"), default='Unknown')
    country = models.ForeignKey(Countries, verbose_name=_("Country"), db_column='country_seq',
                                default=get_default_platform_country, related_name="platforms",
                                on_delete=models.PROTECT)
    call_sign = models.CharField(verbose_name=_("Call Sign"), max_length=10, db_column='call_sign',
                                 help_text=_("Platform call sign, if applicable"), default="------")
    max_speed = models.FloatField(verbose_name=_("Max Speed"), db_column='maximum_speed',
                                  help_text=_("Maximum speed of the platform in knots"), default=-999)
    ices_code = models.CharField(verbose_name=_("ICES Code"), db_column='ices_code', max_length=4, blank=True,
                                 null=True, help_text=f"<a href='https://vocab.ices.dk/' role='link' title='{_("visit the ICES vocabulary lookup tool")}' target='_blank' rel='noopener noreferrer'><span class='bi bi-globe2 me-1'></span>{_("ICES vocabulary Lookup")}</a>")
    ship_code = models.CharField(verbose_name=_("Ship Code"), db_column='ship_code', max_length=6, blank=True,
                                 null=True, help_text=_("OSCruise code"))

    legacy = models.BooleanField(verbose_name=_("Legacy Code"), default=True, db_column='legacy')

    class Meta:
        db_table = 'md_lu_platforms'
        ordering = ['name']

    def __str__(self):
        return self.name


class Positions(models.Model):
    name = models.CharField(verbose_name=_("Name"), max_length=30, db_column='name')
    description = models.CharField(verbose_name=_("Description"), max_length=255, db_column='description')

    class Meta:
        db_table = 'md_lu_positions'
        ordering = ['name']

    def __str__(self):
        return f"{self.name} - {self.description}"


class Programs(models.Model):
    acronym = models.CharField(verbose_name=_("Acronym"), null=True, blank=True, max_length=10, db_column='acronym')
    name = models.CharField(verbose_name=_("Name"), max_length=65, unique=True, db_column='name')
    description = models.CharField(verbose_name=_("Description"), max_length=255, blank=True, null=True,
                                   db_column='description')

    legacy = models.BooleanField(verbose_name=_("Legacy Code"), default=True, db_column='legacy')

    class Meta:
        db_table = 'md_lu_programs'
        ordering = ['name']

    def __str__(self):
        return f'{self.acronym} - {self.name}'


class Status(models.Model):
    name = models.CharField(verbose_name=_("Name"), max_length=45, unique=True, db_column='name')
    description = models.CharField(verbose_name=_("Description"), max_length=255, blank=True, null=True,
                                   db_column='description')

    class Meta:
        db_table = 'md_lu_status'
        ordering = ['name']

    def __str__(self):
        return f'{self.name} - {self.description}'


class Missions(models.Model):
    name = models.CharField(verbose_name=_("Name"), max_length=20,
                            help_text=_("The name of the cruise e.g 'CAR2025002'"), db_column='name', unique=True)
    descriptor = models.CharField(verbose_name=_("Descriptor"), max_length=20, blank=True, null=True,
                                  help_text=_("MEDS assigned description of the cruise e.g '18QL25002'"),
                                  db_column='meds_descriptor')
    descriptor_approved = models.BooleanField(verbose_name=_("Descriptor Approved"), default=False, db_column='descriptor_approved',
                                              help_text=_("Indicates if MEDS has approved the descriptor for this mission"))
    platform = models.ForeignKey(Platforms, verbose_name=_("Ship/Platform"), on_delete=models.PROTECT,
                                 related_name='cruises', db_column='platform_seq')
    program = models.ForeignKey(Programs, verbose_name=_("Program"), on_delete=models.PROTECT, related_name='missions',
                                db_column='program_seq')
    ppt_id = models.IntegerField(verbose_name=_("PPT id"), blank=True, null=True,
                                 help_text=_("Project Planning Tool ID to link to project details"), db_column='ppt_id')

    organizations = models.ManyToManyField(Organizations, verbose_name=_("Organizations"),
                                           through='MissionOrganizations')

    last_updated_by = models.ForeignKey(MardidUser, verbose_name=_("Updated by"), on_delete=models.PROTECT, db_column='updated_by')
    last_updated_date = models.DateTimeField(verbose_name=_("Updated Date"), auto_now=True, db_column='created_date')

    class Meta:
        db_table = 'md_missions'
        ordering = ['name']

    @property
    def unapproved_descriptor(self) -> str | None:
        year = self.start_date.year if self.start_date else None
        ship_code = self.platform.ship_code if self.platform and self.platform.ship_code else None
        post_fix = self.name[-3:] if len(self.name) >= 3 else None
        if year and ship_code and post_fix:
            return f"{ship_code}{year}{post_fix}"

        return None

    @property
    def start_date(self):
        first_leg = self.legs.order_by('start_date').first()
        return first_leg.start_date if first_leg else None

    @property
    def end_date(self):
        last_leg = self.legs.order_by('-end_date').first()
        return last_leg.end_date if last_leg else None

    @property
    def cheif_scientist(self):
        chief = self.legs.filter(participants__position__name__iexact='chief scientist')
        return ', '.join([chief]) if chief else None

    @property
    def dataset_completion(self):
        datasets = self.datasets.all()
        if not datasets:
            return 0

        completed = datasets.filter(status__name__iexact='complete').count()
        return int((completed / datasets.count()) * 100)

    @property
    def mission_path(self) -> Path:
        year = str(self.start_date.year)
        decade = f'{year[:3]}X'

        return Path(decade, year, self.name.upper())


    def __str__(self):
        return f'{self.name} - {self.descriptor}'


class MissionOrganizations(models.Model):
    id = models.AutoField(primary_key=True, db_column='mission_organization_seq')

    mission = models.ForeignKey(Missions, verbose_name=_("Mission"), on_delete=models.CASCADE,
                                related_name='mission_organizations', db_column='mission_seq')
    organization = models.ForeignKey(Organizations, verbose_name=_("Organization"), on_delete=models.PROTECT,
                                     related_name='organization_missions', db_column='organization_seq')

    class Meta:
        db_table = 'md_mission_organizations'
        ordering = ['mission', 'organization']


class Legs(models.Model):
    id = models.AutoField(primary_key=True, db_column='leg_seq')

    mission = models.ForeignKey(Missions, verbose_name=_("Mission"), on_delete=models.CASCADE, related_name='legs',
                                db_column='mission_seq')
    start_date = models.DateField(verbose_name=_("Start Date"), db_column='start_date')
    end_date = models.DateField(verbose_name=_("End Date"), db_column='end_date')
    description = models.CharField(verbose_name=_("Description"), max_length=255, blank=True, null=True,
                                   db_column='description')

    regions = models.ManyToManyField('GeographicRegions', verbose_name=_("Geographic Regions"),
                                     through='MissionRegions')

    class Meta:
        db_table = 'md_legs'
        ordering = ['start_date', 'end_date']

    @property
    def chief_scientist(self):
        chief = self.leg_participants.filter(position__name__iexact='chief scientist').first()
        return f'{chief.participant}' if chief else None

    def __str__(self):
        return f'{self.mission.name} - Leg {self.number} ({self.start_date} to {self.end_date})'


class MissionParticipants(models.Model):
    id = models.AutoField(primary_key=True, db_column='mission_participant_seq')

    leg = models.ForeignKey(Legs, verbose_name=_("Leg"), on_delete=models.CASCADE,
                            related_name='leg_participants', db_column='leg_seq')
    participant = models.ForeignKey(Participants, verbose_name=_("Participant"), on_delete=models.PROTECT,
                                    related_name='participant_legs', db_column='participant_seq')
    position = models.ForeignKey(Positions, verbose_name=_("Position"), on_delete=models.PROTECT,
                                 related_name='position_legs', db_column='position_seq')

    class Meta:
        db_table = 'md_mission_participants'
        ordering = ['leg', 'position']

    def __str__(self):
        return f'{self.participant} - {self.position} on {self.leg}'


class GeographicRegions(models.Model):
    name = models.CharField(verbose_name=_('Name'), max_length=50, unique=True, db_column='name')
    description = models.CharField(verbose_name=_('Description'), max_length=255, blank=True, null=True,
                                   db_column='description')

    legacy = models.BooleanField(verbose_name=_("Legacy Code"), default=True, db_column='legacy')

    def __str__(self):
        return f'{self.name}'

    class Meta:
        db_table = 'md_lu_geographic_regions'
        ordering = ['name']


class MissionRegions(models.Model):
    id = models.AutoField(primary_key=True, db_column='mission_region_seq')

    leg = models.ForeignKey(Legs, verbose_name=_("Leg"), on_delete=models.CASCADE, db_column='leg_seq'
                            , related_name='leg_regions')
    region = models.ForeignKey(GeographicRegions, verbose_name=_("Region"), on_delete=models.PROTECT,
                               related_name='region_legs', db_column='geographic_region_seq')

    class Meta:
        db_table = 'md_mission_regions'
        ordering = ['leg', 'region']


class Datasets(models.Model):
    id = models.AutoField(primary_key=True, db_column='dataset_seq')

    mission = models.ForeignKey(Missions, on_delete=models.CASCADE, related_name="datasets", db_column='mission_seq')
    datatype = models.ForeignKey(DataTypes, on_delete=models.PROTECT, related_name="datasets", null=True, blank=True,
                                  db_column='data_type_seq')
    directory = models.CharField(max_length=255, blank=True, null=True,
                                    verbose_name=_("Legacy File Location"),
                                    help_text=_("The location of the files in the legacy system, if applicable"),
                                    db_column='legacy_file_location')
    status = models.ForeignKey(DatasetStatus, verbose_name=_("Dataset Status"), on_delete=models.PROTECT,
                               related_name="datasets", db_column='dataset_status_seq')

    subscribers = models.ManyToManyField(MardidUser, verbose_name=_("Subscribers"), through='DatasetSubscribers')

    @property
    def current_files(self):
        return self.files.filter(is_archived=False)

    @property
    def archived_files(self):
        return self.files.filter(is_archived=True)

    @property
    def get_dataset_root_path(self):
        return Path(self.mission.mission_path, self.directory)

    def __str__(self):
        return f'{self.datatype} : {self.status}'

    class Meta:
        db_table = 'md_datasets'
        ordering = ['mission', 'datatype', 'directory']


class DatasetSubscribers(models.Model):
    id = models.AutoField(primary_key=True, db_column='subscriber_seq')
    dataset = models.ForeignKey(Datasets, verbose_name=_("Dataset"), on_delete=models.CASCADE, related_name='subscriber_datasets',
                                db_column='dataset_seq')
    subscriber = models.ForeignKey(MardidUser, db_constraint=False, verbose_name=_("Subscriber"), on_delete=models.CASCADE,
                                   related_name='dataset_subscribers', db_column='user_seq')

    class Meta:
        db_table = 'MD_APPLICATION_DATASET_SUBSCRIBERS'


class DataFiles(models.Model):
    id = models.AutoField(primary_key=True, db_column='file_seq')

    filename = models.CharField(verbose_name=_("File Name"), max_length=100, db_column='filename')
    file_type = models.ForeignKey(FileTypes, on_delete=models.PROTECT, related_name='files', db_column='file_type_seq')
    dataset = models.ForeignKey(Datasets, on_delete=models.CASCADE, blank=True, null=True, related_name='files', db_column='dir_seq')
    is_archived = models.BooleanField(verbose_name=_("Is archived"), default=False, db_column='is_archived')
    archived_date = models.DateTimeField(verbose_name=_("Archived Date"), blank=True, null=True, db_column='archived_date')

    submitted_by = models.ForeignKey(MardidUser, db_constraint=False, on_delete=models.PROTECT, db_column='submitted_by')
    submitted_date = models.DateTimeField(auto_now_add=True, db_column='submitted_date')

    def __str__(self):
        return self.filename

    class Meta:
        db_table = 'md_files'
        ordering = ['filename']

    @property
    def file(self) -> File:
        file_loc = Path(settings.MEDIA_OUT, self.dataset.mission.mission_path, self.dataset.directory, self.filename)
        if not file_loc.exists():
            raise FileNotFoundError(f"File not found at {file_loc}")

        with open(file_loc, 'rb') as file:
            file_pointer = File(file).read()
        return File(file_pointer, self.filename)

    @property
    def archived_filename(self):
        if self.is_archived:
            timestamp = self.archived_date.strftime('%Y%m%d%H%M%S')
            return f"{timestamp}_{self.filename}"

        return self.filename


class ProcessingStatus(models.Model):
    id = models.AutoField(primary_key=True, db_column='processing_seq')

    dataset = models.ForeignKey(Datasets, verbose_name=_("Dataset"), on_delete=models.CASCADE, related_name='processing',
                                db_column='dataset_seq')
    assigned_to = models.ForeignKey(MardidUser, db_constraint=False, verbose_name=_("Assigned"), on_delete=models.PROTECT,
                                    related_name='processing', db_column='assigned_to')
    assigned_date = models.DateTimeField(auto_now=True, db_column='assigned_date')
    status = models.ForeignKey(Status, verbose_name=_("Status"), on_delete=models.PROTECT, related_name='processing',
                               db_column='status_seq')

    class Meta:
        db_table = 'md_dataset_processing_status'


class Comments(models.Model):

    author = models.ForeignKey(MardidUser, db_constraint=False, on_delete=models.PROTECT, db_column='author_seq')
    comment = models.CharField(max_length=255, verbose_name=_("Comments"), db_column='comment')
    comment_date = models.DateTimeField(auto_now_add=True, db_column='comment_date')

    class Meta:
        abstract = True
        ordering = ['-comment_date']

    def __str__(self):
        return f"{self.author} - {self.comment}"

class MissionComments(Comments):
    id = models.AutoField(primary_key=True, db_column='mission_comment_seq')

    mission = models.ForeignKey(Missions, verbose_name=_("Mission"), on_delete=models.CASCADE, related_name='comments',
                                db_column='mission_seq')

    class Meta:
        db_table = 'md_mission_comments'


class DataFileComments(Comments):
    id = models.AutoField(primary_key=True, db_column='file_comment_seq')

    datafile = models.ForeignKey(DataFiles, verbose_name=_("Data File"), on_delete=models.CASCADE,
                                 related_name='comments', db_column='file_seq')

    class Meta:
        db_table = 'md_file_comments'


class DatasetComments(Comments):
    id = models.AutoField(primary_key=True, db_column='dataset_comment_seq')

    dataset = models.ForeignKey(Datasets, verbose_name=_("Dataset"), on_delete=models.CASCADE, related_name='comments',
                                db_column='dataset_seq')
    class Meta:
        db_table = 'md_dataset_comments'
