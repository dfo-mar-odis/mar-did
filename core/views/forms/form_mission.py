import logging

from datetime import datetime

from pathlib import Path

from bs4 import BeautifulSoup

from functools import partial

from django import forms
from django.conf import settings
from django.forms.widgets import Select
from django.http import Http404
from django.contrib.auth.models import User
from django.http.response import HttpResponse, HttpResponseForbidden
from django.template.context_processors import csrf
from django.views.generic.base import TemplateView
from django.urls import path, reverse_lazy, reverse
from django.template.loader import render_to_string
from django.utils.translation import gettext as _
from django.contrib.auth.mixins import LoginRequiredMixin

from crispy_forms.helper import FormHelper
from crispy_forms.layout import Layout, Div, Row, Column, Field, Hidden
from crispy_forms.bootstrap import StrictButton
from crispy_forms.utils import render_crispy_form

from core import models
from core.models import MardidUser
from core.utils import file_intake, dataset_download

from core.utils.authentication import redirect_if_not_authenticated
from core.views.forms import form_multiselect
from core.views.forms.form_multiselect import remove_from_list, add_to_list
from custom_widgets.widgets import TooltipSelect, FieldWithButton, InstructionModelChoiceField

logger = logging.getLogger(__name__)

class CreateMission(LoginRequiredMixin, TemplateView):
    template_name = 'core/forms/form_mission.html'

    def dispatch(self, request, *args, **kwargs):
        if response:=redirect_if_not_authenticated(request):
            return response

        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)

        context['title'] = _('Create Mission')
        context['mission_form'] = MissionForm(user=self.request.user)

        return context


class UpdateMission(TemplateView):
    template_name = 'core/forms/form_mission.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)

        context['title'] = _('Updated Mission')

        try:
            context['object'] = models.Missions.objects.get(pk=self.kwargs['mission_id'])
        except models.Missions.DoesNotExist:
            raise Http404(_("Mission not found."))

        context['mission_form'] = MissionForm(user=self.request.user, instance=context['object'])
        context['mission_legs_form'] = MissionLegForm(context['object'])
        context['mission_datasets_form'] = MissionDatasetsForm(context['object'])
        if self.request.user:
            context['mission_comments_form'] = MissionCommentsForm(context['object'], self.request.user)

        return context


class MissionCommentsForm(forms.ModelForm):
    class Meta:
        model = models.MissionComments
        fields = '__all__'

    def __init__(self, mission: models.Missions, author: User, *args, **kwargs):
        mission_id = mission.pk if mission is not None else -1

        initial = kwargs.pop('initial') if 'initial' in kwargs else {}

        super(MissionCommentsForm, self).__init__(initial=initial, *args, **kwargs)

        self.helper = FormHelper()
        self.helper.form_tag = False

        self.helper.layout = Layout(
            Div(
                Hidden('mission', mission_id),
                Hidden('author', author.pk),
                Row(
                    Column(Field('comment'), css_class='form-control-sm'),
                ),
                css_class="card card-body mb-2 border border-dark bg-light"
            )
        )

        if mission_id > 0:
            if self.instance.pk:
                submit_url = reverse_lazy('core:update_mission_comment', args=[mission_id, self.instance.pk])
            else:
                submit_url = reverse_lazy('core:add_mission_comment', args=[mission_id])

            button_div = Div()
            btn_submit_attrs = {
                'title': _("Add Comment"),
                'hx-target': "#form_id_mission_comments",
                'hx-post': submit_url
            }

            btn_label = _("Add Comment")
            btn_submit = StrictButton(f'<span class="bi bi-check-square me-2"></span>{btn_label}',
                                      css_class='btn btn-sm btn-primary mb-1',
                                      **btn_submit_attrs)
            button_div.append(btn_submit)
            self.helper.layout.fields[0].fields.append(button_div)



class MissionDatasetsForm(forms.ModelForm):
    class Meta:
        model = models.Datasets
        exclude = ['subscribers']

    def init_datatype_field(self):
        all_datatypes = list(models.DataTypes.objects.all())

        non_legacy = [o for o in all_datatypes if not o.legacy]
        legacy = [o for o in all_datatypes if o.legacy]
        datatype_choices = (
                [(None, '----------')] +
                [(p.pk, p) for p in non_legacy] +
                [(None, '----------')] +
                [(p.pk, p) for p in legacy]
        )
        self.fields['datatype'].widget = Select(
            attrs={'class': 'form-select form-select-sm'},
            choices=datatype_choices,
        )

    def clean(self):
        cleaned_data = super().clean()
        mission = cleaned_data.get('mission')
        datatype = cleaned_data.get('datatype')

        if mission and datatype:
            if models.Datasets.objects.filter(mission=mission, datatype=datatype).exists():
                raise forms.ValidationError(
                    _("A dataset with this type already exists in the mission.")
                )

        return cleaned_data

    # if mission is none this will return a form with no submit buttons. It's only intended to get updated UI elements
    def __init__(self, mission: models.Missions | None = None, *args, **kwargs):
        mission_id = mission.pk if mission is not None else -1
        initial = kwargs.pop('initial') if 'initial' in kwargs else {}
        initial['status'] = models.DatasetStatus.objects.get(name__iexact='expected')

        super(MissionDatasetsForm, self).__init__(initial=initial, *args, **kwargs)

        self.init_datatype_field()

        self.helper = FormHelper()
        self.helper.form_tag = False

        self.helper.layout = Layout(
            Div(
                Hidden('mission', mission_id),
                Row(
                    Column(Field('datatype', css_class="form-select-sm")),
                    Column(Field('status', css_class="form-select-sm")),
                ),
                Row(
                    Column(Field('directory', css_class='form-control-sm')),
                ),
                css_class=""
            )
        )

        if mission_id > 0:
            submit_url = reverse_lazy('core:add_mission_dataset', args=[mission_id])

            button_div = Div()
            btn_submit_attrs = {
                'title': _("Add Dataset"),
                'hx-target': "#form_id_mission_datasets",
                'hx-post': submit_url
            }

            btn_label = _("Add Dataset")
            btn_submit = StrictButton(f'<span class="bi bi-check-square me-2"></span>{btn_label}',
                                      css_class='btn btn-sm btn-primary mb-1',
                                      **btn_submit_attrs)
            button_div.append(btn_submit)
            self.helper.layout.fields[0].fields.append(button_div)

    def save(self, commit=True):
        dataset = super(MissionDatasetsForm, self).save(commit=False)

        if commit:
            dataset.save()

        if dataset.datatype.legacy:
            dataset.datatype.legacy = False
            dataset.datatype.save()

        return dataset

class MissionLegForm(form_multiselect.MultiselectFieldForm):
    chief_scientist = InstructionModelChoiceField(
        queryset=models.Participants.objects.all(),
        label=_("Chief Scientist"),
        widget=forms.Select(
            attrs={"class": "form-select form-select-sm"}
        ),
        instruction_model=models.FieldInstructions,
        instruction_lookup={
            "form_name": "MissionLegForm",
            "field_name": "chief_scientist",
        },
        instruction_field="instructions",
    )

    regions_select = forms.ModelChoiceField(
        queryset=models.GeographicRegions.objects.none(),
        label=_("Select Geographic Locations*"),
        required=False,
        widget=forms.Select(attrs={'class': 'form-select form-select-sm'})
    )
    regions = forms.ModelMultipleChoiceField(
        queryset=models.GeographicRegions.objects.none(),
        required=False,
        label=_("Geographic Locations")
    )

    class Meta:
        model = models.Legs
        fields = '__all__'

        widgets = {
            'start_date': forms.DateInput(attrs={'type': 'date', 'max': '9999-12-31'}),
            'end_date': forms.DateInput(attrs={'type': 'date', 'max': '9999-12-31'}),
        }

    def get_multiselect_context(self, prefix) -> form_multiselect.MultiselectContext | None:
        return MULTISELECT_CONTEXT_REGISTER.get(prefix, None)

    def clean_regions_select(self):
        return self.clean_multiselect_field('regions', models.GeographicRegions)

    def clean_regions(self):
        prefix = 'regions'
        cleaned_regions = self.clean_multiselect_field(prefix, models.GeographicRegions)
        if not cleaned_regions:
            self.add_error(f'{prefix}_select', _("At least one geographic region must be added."))  # Non-field error
            self.fields[f'{prefix}_select'].widget.attrs.update({'class': 'is-invalid'})  # Highlight field

        return cleaned_regions

    def clean(self):
        cleaned_data = super().clean()
        start_date = cleaned_data.get('start_date')
        end_date = cleaned_data.get('end_date')

        if start_date and end_date and start_date > end_date:
            raise forms.ValidationError(_("Start date cannot be after end date."))

        legs = self.mission.legs.all()
        if self.instance.pk:
            legs = legs.exclude(pk=self.instance.pk)

        if legs.filter(start_date__lt=end_date, end_date__gt=start_date).exists():
            raise forms.ValidationError(_("Leg dates cannot overlap with existing legs"))
        return cleaned_data

    def init_regions_field(self):
        all_regions = list(models.GeographicRegions.objects.all())

        non_legacy = [o for o in all_regions if not o.legacy]
        legacy = [o for o in all_regions if o.legacy]
        reg_choices = (
                [(None, '----------')] +
                [(o.pk, f'{o.name} - {o.description if o.description else "No Description"}') for o in non_legacy] +
                [(None, '----------')] +
                [(o.pk, f'{o.name} - {o.description if o.description else "No Description"}') for o in legacy]
        )

        self.fields['regions_select'].widget = TooltipSelect(
            attrs={'class': 'form-select form-select-sm'},
            choices=reg_choices,
        )

    def init_chief_scientist_field(self):
        all_chief_scientists = list(models.Participants.objects.all())

        non_legacy = [o for o in all_chief_scientists if not o.legacy]
        legacy = [o for o in all_chief_scientists if o.legacy]
        chief_scientist_choices = (
                [(None, '----------')] +
                [(p.pk, p) for p in non_legacy] +
                [(None, '----------')] +
                [(p.pk, p) for p in legacy]
        )
        self.fields['chief_scientist'].widget = Select(
            attrs={'class': 'form-select form-select-sm'},
            choices=chief_scientist_choices,
        )

    # if mission is none this will return a form with no submit buttons. It's only intended to get updated UI elements
    def __init__(self, mission: models.Missions | None = None, *args, **kwargs):
        self.mission = mission
        mission_id = mission.pk if mission is not None else -1
        initial = kwargs.pop('initial') if 'initial' in kwargs else {}
        if 'instance' in kwargs:
            leg = kwargs['instance']
            chief_scientist = leg.leg_participants.filter(position__name__iexact="Chief Scientist")
            if chief_scientist.exists():
                chief_scientist = chief_scientist.first()
                initial = kwargs.pop('initial') if 'initial' in kwargs else {}
                initial['chief_scientist'] = chief_scientist.participant.pk

        super(MissionLegForm, self).__init__(initial=initial, *args, **kwargs)

        for field in self.fields.values():
            if isinstance(field, InstructionModelChoiceField):
                field.apply_instruction_label()

        regions_container = self.init_lookup('regions')
        self.init_regions_field()
        self.init_chief_scientist_field()

        self.helper = FormHelper()
        self.helper.form_tag = False

        self.helper.layout = Layout(
            Div(
                Hidden('mission', mission_id),
                Row(
                    Column(Field('start_date', css_class='form-control-sm')),
                    Column(Field('end_date', css_class='form-control-sm')),
                    Column(Field('description', css_class='form-control-sm')),
                ),
                Row(
                    Column(Field('chief_scientist', css_class='form-select-sm')),
                ),
                Row(
                    Column(regions_container),
                ),
                css_class="card card-body mb-2 border border-dark bg-light"
            ),
        )

        if mission_id > 0:
            # if an instant is present then we're going to use the 'update_mission' url, otherwise we'll use the url
            # to create a new mission
            if self.instance.pk:
                submit_url = reverse_lazy('core:update_mission_leg', args=[mission_id, self.instance.pk])
            else:
                submit_url = reverse_lazy('core:add_mission_leg', args=[mission_id])

            button_div = Div()
            btn_submit_attrs = {
                'title': _("Submit"),
                'hx-target': "#form_id_mission_legs",
                'hx-post': submit_url
            }

            btn_label = _("Save Leg")
            btn_submit = StrictButton(f'<span class="bi bi-check-square me-2"></span>{btn_label}',
                                      css_class='btn btn-sm btn-primary mb-1',
                                      **btn_submit_attrs)
            button_div.append(btn_submit)

            btn_new_leg_attrs = {
                'hx-target': "#form_id_mission_legs",
                'hx-get': reverse_lazy('core:mission_leg_form_clear', args=[mission_id]),
            }
            btn_label_new = _("New Leg")
            btn_new = StrictButton(f'<span class="bi bi-check-square me-2"></span>{btn_label_new}',
                                   css_class='btn btn-sm btn-secondary mb-1',
                                   **btn_new_leg_attrs)
            button_div.append(btn_new)
            self.helper.layout.fields[0].fields.append(button_div)

    def save(self, commit=True):
        leg = super(MissionLegForm, self).save(commit=False)

        if commit:
            leg.save()

            regions = self.cleaned_data['regions']
            leg.regions.set(regions)

            # Handle the chief scientist
            chief_scientist = self.cleaned_data.get('chief_scientist')
            if chief_scientist:
                position = models.Positions.objects.get(name__iexact="Chief Scientist")

                # Remove any existing chief scientist for this leg
                models.MissionParticipants.objects.filter(leg=leg, position=position).delete()

                # Add the new chief scientist for this leg
                models.MissionParticipants.objects.update_or_create(
                    leg=leg,
                    position=position,
                    defaults={'participant': chief_scientist}
                )

                for region in leg.regions.filter(legacy=True):
                    if region.legacy:
                        region.legacy = False
                        region.save()

                if chief_scientist.legacy:
                    chief_scientist.legacy = False
                    chief_scientist.save()

        return leg


class MissionForm(form_multiselect.MultiselectFieldForm):
    organizations_select = forms.ModelChoiceField(
        queryset=models.Organizations.objects.none(),
        label=_("Select Organizations"),
        required=False,
        # widget=forms.Select(attrs={'class': 'form-select form-select-sm'})
    )
    organizations = forms.ModelMultipleChoiceField(
        queryset=models.Organizations.objects.none(),
        required=False,
        label=_("Organizations")
    )

    last_updated_by = forms.ModelChoiceField(
    queryset=MardidUser.objects.all(),
    required=False,
    widget=forms.HiddenInput(),
)

    class Meta:
        model = models.Missions
        fields = '__all__'

    def get_multiselect_context(self, prefix) -> form_multiselect.MultiselectContext | None:
        return MULTISELECT_CONTEXT_REGISTER.get(prefix, None)

    def clean_organizations_select(self):
        return self.clean_multiselect_field('organizations', models.Organizations)

    def clean_organizations(self):
        prefix = 'organizations'
        cleaned_regions = self.clean_multiselect_field(prefix, models.Organizations)

        return cleaned_regions

    def init_organization_field(self):
        all_orgs = list(models.Organizations.objects.all())
        tooltips = {o.pk: o.description for o in all_orgs if o.description}

        non_legacy = [o for o in all_orgs if not o.legacy]
        legacy = [o for o in all_orgs if o.legacy]
        org_choices = (
                [(None, '----------')] +
                [(o.pk, f'{o.acronym} - {o.name}') for o in non_legacy] +
                [(None, '----------')] +
                [(o.pk, f'{o.acronym} - {o.name}') for o in legacy]
        )

        self.fields['organizations_select'].widget = TooltipSelect(
            attrs={'class': 'form-select form-select-sm'},
            choices=org_choices,
            tooltips=tooltips,
        )

    def init_program_field(self):
        all_programs = list(models.Programs.objects.all())
        tooltips = {o.pk: o.description for o in all_programs if o.description}

        non_legacy = [o for o in all_programs if not o.legacy]
        legacy = [o for o in all_programs if o.legacy]
        program_choices = (
                [(None, '----------')] +
                [(p.pk, f'{p.acronym} - {p.name}') for p in non_legacy] +
                [(None, '----------')] +
                [(p.pk,  f'{p.acronym} - {p.name}') for p in legacy]
        )
        self.fields['program'].widget = TooltipSelect(
            attrs={'class': 'form-select form-select-sm'},
            choices=program_choices,
            tooltips=tooltips,
        )

    def format_platform_string(self, platform):
        default_call_sign = models.Platforms._meta.get_field('call_sign').default

        ship_code = platform.ship_code if platform.ship_code else "No Ship Code"
        call_sign = platform.call_sign if platform.call_sign != default_call_sign else "No Call Sign"
        return f'{platform.name} - {call_sign} - {ship_code}'

    def init_platform_field(self):
        all_platforms = list(models.Platforms.objects.all())

        non_legacy = [o for o in all_platforms if not o.legacy]
        legacy = [o for o in all_platforms if o.legacy]
        platform_choices = (
                [(None, '----------')] +
                [(p.pk, self.format_platform_string(p)) for p in non_legacy] +
                [(None, '----------')] +
                [(p.pk,  self.format_platform_string(p)) for p in legacy]
        )
        self.fields['platform'].widget = TooltipSelect(
            attrs={'class': 'form-select form-select-sm'},
            choices=platform_choices,
        )

    def __init__(self, *args, user: User|None = None, **kwargs):
        initial = kwargs.pop('initial', {})
        initial['last_updated_by'] = user.pk if user else None

        super(MissionForm, self).__init__(*args, **kwargs, initial=initial)

        organizations_container = self.init_lookup('organizations')

        self.init_program_field()
        self.init_platform_field()
        self.init_organization_field()

        # if an instant is present then we're going to use the 'update_mission' url, otherwise we'll use the url
        # to create a new mission
        if self.instance.pk:
            submit_url = reverse_lazy('core:update_mission', args=[self.instance.pk])
        else:
            submit_url = reverse_lazy('core:new_mission')

        btn_submit_attrs = {
            'title': _("Submit"),
            'hx-target': "#form_id_mission",
            'hx-disabled-elt': "this",
            'hx-post': submit_url,
        }

        btn_label = _("Save Updates")
        btn_submit = StrictButton(f'<span class="bi bi-check-square me-2"></span>{btn_label}',
                                  css_class='btn btn-sm btn-primary mb-1',
                                  **btn_submit_attrs)

        # this is a placeholder button to indicate if the descriptor has been approved.
        # eventually it will be clickable and will send an automated e-mail to MEDS requesting descriptor approval
        approval = _("Not approved")
        approval_class = "btn btn-sm btn-danger"
        approval_icon = '<span class="bi bi-x-square"></span>'
        btn_descriptor_label = ""
        placeholder = _("Optional, if known")
        descriptor_args = {
            'class': 'form-control form-control-sm',
        }
        descriptor_div_args = {'id': 'div_id_descriptor_container'}

        if self.instance.pk:
            if self.instance.descriptor:
                approval = _("Approved")
                approval_class = "btn btn-sm btn-success"
                approval_icon = '<span class="bi bi-check-square"></span>'
                btn_descriptor_label = ""
            elif not self.instance.descriptor_approved:
                descriptor_args["placeholder"] = self.instance.unapproved_descriptor if self.instance.unapproved_descriptor is not None else placeholder
                descriptor_div_args['hx-get'] = reverse_lazy('core:update_mission_descriptor', args=[self.instance.pk])
                descriptor_div_args['hx-trigger'] = 'mission_leg_updated from:body'

        btn_descriptor_attrs = {
            'title': _("Descriptor ") + approval,
            'hx-confirm': _("This functionality isn't implemented yet."),
            'hx-swap': "none",
            'hx-post': ""
        }
        btn_descriptor_submit = StrictButton(f'{approval_icon}{btn_descriptor_label}',
                                  css_class=approval_class,
                                  **btn_descriptor_attrs)

        self.helper = FormHelper()
        self.helper.form_tag = False

        self.helper.layout = Layout(
            Div(
                Field('last_updated_by'),
                Row(
                    Column(Field('name', css_class='form-control-sm')),
                    Column(FieldWithButton(
                        'descriptor',
                        btn_descriptor_submit,
                        field_kwargs=descriptor_args
                    ), **descriptor_div_args),
                    Column(Field('platform', css_class='form-select-sm')),
                    Column(Field('program', css_class='form-select-sm')),
                ),
                Row(
                    Column(organizations_container),
                ),
                Div(
                    btn_submit
                ),
                css_class="card card-body mb-2 border border-dark bg-light"
            ),

        )

    def save(self, commit=True):
        mission = super(MissionForm, self).save(commit=False)

        if commit:
            mission.save()

            organizations = self.cleaned_data['organizations']
            if organizations:
                mission.organizations.set(organizations)
            else:
                mission.organizations.clear()

            # when the user saves, we'll check the used Platform, Program and Organizations and if any of them are
            # legacy we'll update them to be non-legacy since they're being used in an active mission now
            if mission.platform and mission.platform.legacy:
                mission.platform.legacy = False
                mission.platform.save()

            if mission.program and mission.program.legacy:
                mission.program.legacy = False
                mission.program.save()

            for organization in mission.organizations.all():
                if organization.legacy:
                    organization.legacy = False
                    organization.save()

        return mission


def update_mission(request, **kwargs):
    if response := redirect_if_not_authenticated(request):
        return response

    # Review code in core.views.forms.form_mission_reference.update_mission for an example of how
    # to handle the select and multi-select fields together in this view

    # Create a mutable copy of the POST data
    post_data = request.POST.copy()

    if 'mission_id' in kwargs:
        mission_id = int(kwargs.get('mission_id'))
        mission = models.Missions.objects.get(pk=mission_id)
        form = MissionForm(post_data, instance=mission)
    else:
        form = MissionForm(post_data)

    if form.is_valid():
        try:
            mission = form.save()
            response = HttpResponse()
            response['HX-Redirect'] = reverse('core:update_mission_view', args=[mission.id])
            return response
        except Exception as ex:
            logger.error("Failed to save the mission form.")
            logger.exception(ex)
            form.add_error(None, _("An unexpected error occurred while saving the form."))
            crispy = render_crispy_form(form)
            return HttpResponse(crispy)

    crispy = render_crispy_form(form)
    soup = BeautifulSoup(crispy, 'html.parser')
    return HttpResponse(soup)

def update_descriptor(request, mission_id):
    mission = models.Missions.objects.get(pk=mission_id)
    # this is where the code to send the e-mail to MEDS would go, but since that functionality isn't implemented yet
    # we'll just return a message indicating that the functionality isn't implemented.
    form = MissionForm(user=request.user, instance=mission)
    html = render_crispy_form(form)
    soup = BeautifulSoup(html, 'html.parser')
    return HttpResponse(soup.find(id=f'div_id_descriptor_container'))

# used to clear or populate a form
def mission_leg_form(request, mission_id, **kwargs):
    if 'leg_id' in kwargs:
        leg_id = int(kwargs.get('leg_id'))
        leg = models.Legs.objects.get(pk=leg_id)
        mission = leg.mission
        form = MissionLegForm(mission, instance=leg)
    else:
        mission = models.Missions.objects.get(pk=mission_id)
        form = MissionLegForm(mission)

    context = {}
    context.update(csrf(request))
    html = render_crispy_form(form, context=context)
    return HttpResponse(html)


#used to submit a new or updated leg
def mission_leg_update(request, mission_id, **kwargs):
    if response := redirect_if_not_authenticated(request):
        return response

    # Review code in core.views.forms.form_mission_reference.update_mission for an example of how
    # to handle the select and multi-select fields together in this view

    # Create a mutable copy of the POST data
    post_data = request.POST.copy()

    mission = models.Missions.objects.get(pk=mission_id)
    if 'leg_id' in kwargs:
        leg_id = int(kwargs.get('leg_id'))
        mission_leg = models.Legs.objects.get(pk=leg_id)
        form = MissionLegForm(mission, post_data, instance=mission_leg)
    else:
        form = MissionLegForm(mission, post_data)

    if form.is_valid():
        try:
            leg = form.save()
            form = MissionLegForm(mission)
            crispy = render_crispy_form(form)
            soup = BeautifulSoup(crispy, 'html.parser')

            response = HttpResponse(soup)
            response['HX-Trigger'] = 'mission_leg_updated'
            return response
        except Exception as ex:
            logger.error("Failed to save the mission leg form.")
            logger.exception(ex)
            form.add_error(None, _("An unexpected error occurred while saving the form."))
            crispy = render_crispy_form(form)
            return HttpResponse(crispy)

    crispy = render_crispy_form(form)
    soup = BeautifulSoup(crispy, 'html.parser')
    return HttpResponse(soup)


def mission_leg_list(request, mission_id):
    mission = models.Missions.objects.get(pk=mission_id)

    context = {
        'mission': mission,
        'user': request.user
    }
    context.update(csrf(request))
    html = render_to_string('core/partials/table_mission_legs.html', context=context)
    return HttpResponse(html)


def mission_leg_delete(request, mission_id, leg_id):
    if response := redirect_if_not_authenticated(request):
        return response

    leg = models.Legs.objects.get(pk=leg_id)
    leg.delete()

    response = HttpResponse()
    response['HX-Trigger'] = 'mission_leg_updated'
    return response


def mission_dataset_update(request, mission_id, **kwargs):
    if response := redirect_if_not_authenticated(request):
        return response

    # Review code in core.views.forms.form_mission_reference.update_mission for an example of how
    # to handle the select and multi-select fields together in this view

    # Create a mutable copy of the POST data
    post_data = request.POST.copy()

    mission = models.Missions.objects.get(pk=mission_id)
    form = MissionDatasetsForm(mission, post_data)

    if form.is_valid():
        try:
            dataset = form.save()
            form = MissionDatasetsForm(mission)
            crispy = render_crispy_form(form)
            soup = BeautifulSoup(crispy, 'html.parser')

            response = HttpResponse(soup)
            response['HX-Trigger'] = 'mission_dataset_updated'
            return response
        except Exception as ex:
            logger.error("Failed to save the mission dataset form.")
            logger.exception(ex)
            form.add_error(None, _("An unexpected error occurred while saving the form."))
            crispy = render_crispy_form(form)
            return HttpResponse(crispy)

    crispy = render_crispy_form(form)
    soup = BeautifulSoup(crispy, 'html.parser')
    return HttpResponse(soup)


def mission_dataset_list(request, mission_id):
    mission = models.Missions.objects.get(pk=mission_id)

    context = {
        'mission': mission,
        'user': request.user
    }
    html = render_to_string('core/partials/table_mission_datasets.html', context=context, request=request)
    return HttpResponse(html)


def mission_dataset_delete(request, mission_id, dataset_id):
    if response := redirect_if_not_authenticated(request):
        return response

    dataset = models.Datasets.objects.get(pk=dataset_id)
    if dataset.files.all().count() > 0:
        return HttpResponseForbidden(_("Cannot delete a dataset that has files. Please delete the files from the dataset view first."))

    dataset.delete()

    return HttpResponse()


# used to clear or populate a form
def mission_comment_form(request, mission_id, **kwargs):
    if 'comment_id' in kwargs:
        comment_id = int(kwargs.get('comment_id'))
        comment = models.MissionComments.objects.get(pk=comment_id)
        mission = comment.mission
        form = MissionCommentsForm(mission, request.user, instance=comment)
    else:
        mission = models.Missions.objects.get(pk=mission_id)
        form = MissionCommentsForm(mission, request.user)

    html = render_crispy_form(form)
    return HttpResponse(html)


def mission_comment_update(request, mission_id, **kwargs):
    if response := redirect_if_not_authenticated(request):
        return response

    # Create a mutable copy of the POST data
    post_data = request.POST.copy()

    mission = models.Missions.objects.get(pk=mission_id)
    if 'comment_id' in kwargs:
        comment_id = int(kwargs.get('comment_id'))
        mission_comment = models.MissionComments.objects.get(pk=comment_id)
        form = MissionCommentsForm(mission, request.user, post_data, instance=mission_comment)
    else:
        form = MissionCommentsForm(mission, request.user, post_data)

    if form.is_valid():
        try:
            form.save()
            form = MissionCommentsForm(mission, request.user)
            crispy = render_crispy_form(form)
            soup = BeautifulSoup(crispy, 'html.parser')

            response = HttpResponse(soup)
            response['HX-Trigger'] = 'mission_comment_updated'
            return response
        except Exception as ex:
            logger.error("Failed to save the mission comment form.")
            logger.exception(ex)
            form.add_error(None, _("An unexpected error occurred while saving the form."))
            crispy = render_crispy_form(form)
            return HttpResponse(crispy)

    crispy = render_crispy_form(form)
    soup = BeautifulSoup(crispy, 'html.parser')
    return HttpResponse(soup)


def mission_comment_list(request, mission_id):
    mission = models.Missions.objects.get(pk=mission_id)

    context = {
        'mission': mission,
        'user': request.user
    }
    html = render_to_string('core/partials/table_mission_comments.html', context=context, request=request)
    return HttpResponse(html)


def mission_comment_delete(request, mission_id, comment_id):
    if response := redirect_if_not_authenticated(request):
        return response

    comment = models.MissionComments.objects.get(pk=comment_id)
    comment.delete()

    return HttpResponse()


def scan_in_directory(request, mission_id):
    if redirect := redirect_if_not_authenticated(request):
        return redirect

    user = request.user
    mission = models.Missions.objects.get(pk=mission_id)
    dir_listing = file_intake.scan_directories(user=user, mission=mission)

    soup = BeautifulSoup("", "html.parser")

    def add_all_button_row():
        soup.insert(0, button_row := soup.new_tag("div", attrs={'id': 'div_id_intake_button_row', 'class': 'row mb-2'}))
        button_row.append(soup.new_tag("div", attrs={'class': 'col'}))
        button_row.append(button_col := soup.new_tag("div", attrs={'class': 'col-auto'}))
        button_col.append(move_button := soup.new_tag("button", attrs={'id': 'button_intake_move_all', 'class': 'btn btn-warning btn-sm btn-intake me-1'}))
        button_col.append(copy_button := soup.new_tag("button", attrs={'id': 'button_intake_copy_all', 'class': 'btn btn-secondary btn-sm btn-intake'}))

        move_button.append(soup.new_tag("span", attrs={'class': 'bi bi-check-square me-2'}))
        move_button.append(move_label := soup.new_tag("span"))
        move_label.attrs['title'] = _("Move the data from the input location to the MAR-DID application directory")
        move_label.string = _("Move All")

        copy_button.append(soup.new_tag("span", attrs={'class': 'bi bi-check-square me-2'}))
        copy_button.append(copy_label := soup.new_tag("span"))
        copy_label.attrs['title'] = _("Copy the data from the input location to the MAR-DID application directory")
        copy_label.string = _("Copy All")

        move_button.attrs['hx-delete'] = ""
        move_button.attrs['hx-target'] = "#div_id_intake_button_row"
        move_button.attrs['hx-swap'] = "outerHTML"

        copy_button.attrs['hx-delete'] = ""
        copy_button.attrs['hx-target'] = "#div_id_intake_button_row"
        copy_button.attrs['hx-swap'] = "outerHTML"

    appended = 0
    datatypes = models.DataTypes.objects.order_by("name").all()
    for index, in_dir in enumerate(dir_listing):
        if in_dir['files'] or in_dir['archive']:
            dt_name = settings.DATATYPE_MAPPING.find_mapping(str(in_dir['path']))
            datatype = models.DataTypes.objects.filter(name=dt_name) if dt_name else None
            context = {
                "mission": mission,
                "intake_id": index,
                "path": in_dir['path'],
                "files": in_dir['files'] + in_dir['archive'],
                "datasets": [dt for dt in datatypes],
                "selected": datatype.first().pk if datatype and datatype.exists() else None,
                "message": _("Some files may need to be archived before replacement") if in_dir['archive'] else None
            }
            intake_html = render_to_string('core/partials/components/file_intake_card.html', context=context)
            soup.append(BeautifulSoup(intake_html, "html.parser"))
            appended += 1

    if appended > 1:
        add_all_button_row()

    response = HttpResponse(soup)
    response['HX-Trigger'] = "update_intake"
    return response


def move_data_directory(request, mission_id, copy: bool = True):
    soup = BeautifulSoup("", "html.parser")
    if redirect := redirect_if_not_authenticated(request):
        return redirect

    path_id = request.POST.get("path_id", None)
    if path_id:
        user = request.user
        mission = models.Missions.objects.get(pk=mission_id)
        intake_path = request.POST.get(f"intake_path_{path_id}", None)
        datatype_id = request.POST.get(f"intake_type_{path_id}", None)
        files = None
        try:
            # todo: put in a method for the user to archive files and then retry the move/copy
            #       Or when files are scanned, we know they already exist and user can provide
            #       an archive message then before trying to copy/move existing files.
            res = file_intake.intake_files(user, mission, Path(intake_path), datatype_id, copy=copy)
            if res['needs_archive']:
                files = {"message": _("File(s) need to be archived"), "files": res['needs_archive']}
            if res['created']:
                # todo: leave a text file of moved files.
                moved_files: list[models.DataFiles] = res['created']
                report = Path(settings.MEDIA_IN, mission.mission_path, 'files_moved.txt')
                with open(report, "w+", newline='\n') as file_out:
                    date = datetime.now()
                    file_out.writelines([f"{date}\n\n"])
                    file_out.writelines([f"{elm.filename}\n" for elm in moved_files])
                    file_out.writelines([f"\n{'='*50}\n"])

        except Exception as e:
            logger.exception(e)
            files = {"message": str(e), "files":[f for f in Path(intake_path).iterdir() if f.is_file()]}

        if files:
            datatypes = models.DataTypes.objects.order_by("name").all()
            context = {
                "mission": mission,
                "intake_id": path_id,
                "path": intake_path,
                "files": files['files'],
                "datasets": [dt for dt in datatypes],
                "selected": int(datatype_id) if datatype_id else None,
                "message": files["message"],
            }
            intake_html = render_to_string('core/partials/components/file_intake_card.html', context=context)
            intake_soup = BeautifulSoup(intake_html, "html.parser")
            intake_soup.find(attrs={'class': 'collapse'}).attrs['class'].append('show')
            soup.append(intake_soup)
            return HttpResponse(soup)

    response = HttpResponse()
    response['HX-Trigger'] = "mission_dataset_updated"
    return response


# Registered functions for controlling multi-select UI components.
MULTISELECT_CONTEXT_REGISTER = {
    'regions': form_multiselect.MultiselectContext(
        prefix='regions',
        lookup_model=models.GeographicRegions,
        form_class=MissionLegForm,
        render_function=lambda element: f"{element.name}",
        add_url='core:mission_add_to_list',
        remove_url='core:mission_remove_from_list'
    ),
    'organizations': form_multiselect.MultiselectContext(
        prefix='organizations',
        lookup_model=models.Organizations,
        form_class=MissionForm,
        render_function=lambda element: f"{element.acronym}",
        add_url='core:mission_add_to_list',
        remove_url='core:mission_remove_from_list'
    ),
}

def get_biochem_dataset(request, mission_id):

    mission = models.Missions.objects.get(pk=mission_id)
    name: list[str] = [mission.name, datetime.now().strftime('%Y%m%d%H%M%S')]

    download_filename = "_".join(name)

    zip_buffer = dataset_download.download_biochem_dataset(mission)

    # Create the HTTP response with the zip file
    response = HttpResponse(zip_buffer, content_type='application/zip')
    response['Content-Disposition'] = f'attachment; filename="{download_filename}.zip"'
    response['HX-Trigger-After-Settle'] = "clear_messages"

    return response


urlpatterns = [
    path('mission/view', CreateMission.as_view(), name='new_mission_view'),
    path('mission/view/<int:mission_id>', UpdateMission.as_view(), name='update_mission_view'),
    path('mission/new', update_mission, name='new_mission'),
    path('mission/update/<int:mission_id>', update_mission, name='update_mission'),
    path('mission/update/descriptor/<int:mission_id>', update_descriptor, name='update_mission_descriptor'),

    path('mission/add/<str:prefix>',
         partial(add_to_list, multiselect_context_dict=MULTISELECT_CONTEXT_REGISTER), name='mission_add_to_list'),
    path('mission/remove/<str:prefix>/<int:element_id>',
         partial(remove_from_list, multiselect_context_dict=MULTISELECT_CONTEXT_REGISTER), name='mission_remove_from_list'),

    path('mission/leg/clear/<int:mission_id>', mission_leg_form, name='mission_leg_form_clear'),
    path('mission/leg/clear/<int:mission_id>/<int:leg_id>', mission_leg_form, name='mission_leg_form'),
    path('mission/leg/list/<int:mission_id>', mission_leg_list, name='mission_leg_list'),
    path('mission/leg/add/<int:mission_id>', mission_leg_update, name='add_mission_leg'),
    path('mission/leg/update/<int:mission_id>/<int:leg_id>', mission_leg_update, name='update_mission_leg'),
    path('mission/leg/delete/<int:mission_id>/<int:leg_id>', mission_leg_delete, name='mission_leg_delete'),

    path('mission/dataset/add/<int:mission_id>', mission_dataset_update, name='add_mission_dataset'),
    path('mission/dataset/remove/<int:mission_id>/<int:dataset_id>', mission_dataset_delete, name='delete_mission_dataset'),
    path('mission/dataset/list/<int:mission_id>', mission_dataset_list, name='list_mission_datasets'),

    path('mission/comment/add/<int:mission_id>', mission_comment_update, name='add_mission_comment'),
    path('mission/comment/add/<int:mission_id>/<int:comment_id>', mission_comment_update, name='update_mission_comment'),
    path('mission/comment/remove/<int:mission_id>/<int:comment_id>', mission_comment_delete,
         name='delete_mission_comment'),
    path('mission/comment/update/<int:mission_id>/<int:comment_id>', mission_comment_form, name='mission_comment_form'),
    path('mission/comment/list/<int:mission_id>', mission_comment_list, name='list_mission_comments'),

    path('mission/bulkload/scan/in/<int:mission_id>', scan_in_directory, name='scan_in_directory'),
    path('mission/bulkload/move/in/<int:mission_id>', move_data_directory, kwargs={'copy': False},  name='move_files'),
    path('mission/bulkload/copy/in/<int:mission_id>', move_data_directory, kwargs={'copy': True}, name='copy_files'),

    path('mission/download/biochem/<int:mission_id>', get_biochem_dataset, name='get_biochem_dataset'),
]
