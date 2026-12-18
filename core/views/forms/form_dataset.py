import io
import zipfile

from pathlib import Path
from datetime import datetime

from bs4 import BeautifulSoup
from crispy_forms.bootstrap import StrictButton
from crispy_forms.helper import FormHelper
from crispy_forms.layout import Layout, Hidden, Row, Column, Div, Field
from crispy_forms.utils import render_crispy_form
from django.contrib.auth.models import User
from django.core.mail import send_mail
from django.forms import ModelForm
from django import forms
from django.http import HttpResponse
from django.middleware.csrf import get_token
from django.template.context_processors import csrf
from django.template.loader import render_to_string
from django.urls import path, reverse_lazy
from django.utils.translation import gettext as _
from django.views.generic.base import TemplateView

from core import models
from core.components import get_alert
from core.models import Datasets, DataTypes
from core.utils.authentication import redirect_if_not_authenticated, redirect_if_not_superuser

import logging

from core.utils import file_handler, notifications
from core.utils.file_handler import get_current_working_path, get_files_by_id

logger = logging.getLogger('mardid')


class DatasetSubmissionView(TemplateView):
    template_name = 'core/forms/form_dataset.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        data_object = models.Datasets.objects.get(pk=self.kwargs['dataset_id'])

        # You can't setup crispy forms with a proper file upload dialog so we're going to have to
        # create the form using HTML. I've left this here commented out so future devs will know
        # why this form is handled differently from other forms.
        # context['file_submission_form'] = FileSubmissionForm(data_object)
        context['dataset'] = data_object
        context['status_form'] = DatasetSubmissionStatusForm(instance=data_object)
        context['type_form'] = DatasetSubmissionTypeForm(instance=data_object)
        context['dataset_comments_form'] = DatasetCommentsForm(data_object, self.request.user)
        return context


class DatasetSubmissionArchiveForm(forms.Form):
    archive_message = forms.CharField(
        widget=forms.Textarea(attrs={'rows': 4, 'placeholder': _('Enter archive message...')}),
        label=_('Archive Message'),
        required=True
    )

    def __init__(self, dataset_id, submit_url_alias='core:archive_dataset_files', *args, **kwargs):
        super().__init__(*args, **kwargs)

        submit_url = reverse_lazy(submit_url_alias, args=[dataset_id])

        btn_submit_attrs = {
            'title': _("Archive Previously Loaded Files"),
            'hx-target': "#archive_modal",
            'hx-swap': "outerHTML",
            'hx-indicator': ".htmx-indicator",
            'hx-post': submit_url,
            'onclick': "window.archive_modal.close()"
        }

        btn_label = _("Archive Files")
        btn_submit = StrictButton(f'<span class="bi bi-check-square me-2"></span>{btn_label}',
                                  css_class='btn btn-sm btn-primary mb-1',
                                  **btn_submit_attrs)
        btn_label = _("Cancel")
        btn_submit_attrs['hx-vals'] = '{"cancel": "true"}'
        btn_cancel = StrictButton(f'<span class="bi bi-x-square me-2"></span>{btn_label}',
                                  css_class='btn btn-sm btn-secondary mb-1',
                                  **btn_submit_attrs)
        dialog_attrs = {
            'hx-on:load': 'window.archive_modal.showModal()'
        }
        self.helper = FormHelper()
        self.helper.form_tag = False
        self.helper.layout = Layout(
            Div(
                Row(
                    Column(Field('archive_message'), css_class='form-control-sm'),
                ),
                Div(
                    btn_submit, btn_cancel
                ),
                css_id="div_id_archive_message_form", **dialog_attrs
            )
        )


class DatasetSubmissionTypeForm(ModelForm):
    class Meta:
        model = models.Datasets
        fields = ['datatype']
        labels = {
            'datatype': _('Dataset Type'),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.fields['datatype'].initial = self.instance.datatype.pk if self.instance.datatype else -1

        self.helper = FormHelper()
        self.helper.form_tag = False

        submit_url = reverse_lazy('core:update_dataset_type_form', args=[self.instance.id])

        btn_submit_attrs = {
            'title': _("Update Type"),
            'hx-target': "#form_id_dataset_type",
            'hx-swap': "innerHTML",
            'hx-post': submit_url
        }

        btn_label = _("Update Type")
        btn_submit = StrictButton(f'<span class="bi bi-check-square me-2"></span>{btn_label}',
                                  css_class='btn btn-primary btn-sm mb-1',
                                  **btn_submit_attrs)

        self.helper.layout = Layout(
            Hidden('dataset', self.instance.pk),
            Div(
                Row(
                    Column(Field('datatype'), css_class='form-control-sm'),
                ),
                Div(
                    btn_submit
                ),
                css_class="card card-body mb-2 border border-dark bg-light"
            ),
        )


class DatasetSubmissionStatusForm(ModelForm):
    class Meta:
        model = models.Datasets
        fields = ['status']
        labels = {
            'status': _('Dataset Status'),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.fields['status'].initial = self.instance.status.pk

        self.helper = FormHelper()
        self.helper.form_tag = False

        submit_url = reverse_lazy('core:update_dataset_status_form', args=[self.instance.id])

        btn_submit_attrs = {
            'title': _("Update Status"),
            'hx-target': "#form_id_dataset_status",
            'hx-swap': "innerHTML",
            'hx-post': submit_url
        }

        btn_label = _("Update Status")
        btn_submit = StrictButton(f'<span class="bi bi-check-square me-2"></span>{btn_label}',
                                  css_class='btn btn-primary btn-sm mb-1',
                                  **btn_submit_attrs)

        self.helper.layout = Layout(
            Hidden('dataset', self.instance.pk),
            Div(
                Row(
                    Column(Field('status'), css_class='form-control-sm'),
                ),
                Div(
                    btn_submit
                ),
                css_class="card card-body mb-2 border border-dark bg-light"
            ),
        )


class DatasetCommentsForm(ModelForm):
    class Meta:
        model = models.DatasetComments
        fields = '__all__'

    def __init__(self, dataset: models.Datasets, author: User, *args, **kwargs):
        dataset_id = dataset.pk if dataset is not None else -1

        initial = kwargs.pop('initial') if 'initial' in kwargs else {}

        super(DatasetCommentsForm, self).__init__(initial=initial, *args, **kwargs)

        self.helper = FormHelper()
        self.helper.form_tag = False

        self.helper.layout = Layout(
            Div(
                Hidden('dataset', dataset_id),
                Hidden('author', author.pk),
                Row(
                    Column(Field('comment'), css_class='form-control-sm'),
                ),
                css_class="card card-body mb-2 border border-dark bg-light"
            )
        )

        if dataset_id > 0:
            if self.instance.pk:
                submit_url = reverse_lazy('core:update_dataset_comment', args=[dataset_id, self.instance.pk])
            else:
                submit_url = reverse_lazy('core:add_dataset_comment', args=[dataset_id])

            button_div = Div()
            btn_submit_attrs = {
                'title': _("Add Comment"),
                'hx-target': "#form_id_dataset_comments",
                'hx-post': submit_url
            }

            btn_label = _("Add Comment")
            btn_submit = StrictButton(f'<span class="bi bi-check-square me-2"></span>{btn_label}',
                                      css_class='btn btn-sm btn-primary mb-1',
                                      **btn_submit_attrs)
            button_div.append(btn_submit)
            self.helper.layout.fields[0].fields.append(button_div)

def submit_archive_files(request, dataset_id):
    if response := redirect_if_not_authenticated(request):
        return response

    if request.method == 'GET':
        soup = BeautifulSoup("", "html.parser")
        form = DatasetSubmissionArchiveForm(dataset_id=dataset_id)

        soup.append(dialog := soup.new_tag("dialog", attrs={"id": "archive_modal"}))
        dialog.append(BeautifulSoup(render_crispy_form(form), "html.parser"))
        return HttpResponse(soup)

    if request.method == 'POST' and 'cancel' not in request.POST:
        # The user may be uploading new files to replace existing files, if uploading new files we'll find
        # files that share the names of the new files being uploaded. If the user is archiving existing files
        # without replacing them, then we'll use the IDs from the 'dataset_files' variable to find the files
        # to archive.
        files = request.FILES.getlist('files')
        file_ids = [int(fid) for fid in request.POST.getlist('dataset_files') if fid != '']

        form = DatasetSubmissionArchiveForm(dataset_id=dataset_id, data=request.POST)
        existing_files = []
        file_names = []
        if files:
            file_names = [file.name for file in files]
            existing_files = file_handler.validate_files_by_name(request.user, dataset_id, file_names)
        elif file_ids:
            existing_files = file_handler.validate_files_by_id(request.user, dataset_id, file_ids)

        if existing_files:
            if form.is_valid():
                message = form.cleaned_data['archive_message']

                try:
                    file_handler.archive_files_by_name(request.user, dataset_id, [f.filename for f in existing_files], message)

                except Exception as ex:
                    logger.error("Failed to archive files and save new files.")
                    logger.exception(ex)
                    form.add_error(None, _("An unexpected error occurred while archiving and saving files."))
                    form.add_error(None, str(ex))

                    soup = BeautifulSoup("", "html.parser")
                    soup.append(dialog := soup.new_tag("dialog", attrs={"id": "archive_modal"}))
                    dialog.append(BeautifulSoup(render_crispy_form(form), "html.parser"))
                    return HttpResponse(soup)
            else:
                soup = BeautifulSoup("", "html.parser")
                soup.append(dialog := soup.new_tag("dialog", attrs={"id": "archive_modal"}))
                dialog.append(BeautifulSoup(render_crispy_form(form), "html.parser"))
                if file_names:
                    msg_area = dialog.find(id="div_id_archive_message_form")
                    msg_area.append(alert:=soup.new_tag("div", attrs={"class": "alert alert-warning"}))
                    alert.append(msg:=soup.new_tag("div"))
                    msg.string = _("One or more files already exist.")
                    alert.append(ul:=soup.new_tag("ul", attrs={"class": "overflow-auto", "style": "max-height: 100px;"}))
                    for f in existing_files:
                        ul.append(li:=soup.new_tag("li"))
                        li.string = f.filename
                return HttpResponse(soup)

        if files:
            for status in file_handler.save_files(request.user, dataset_id, files):
                logger.debug(f"file: {status['file']} - exception: {status['exception']}")

    response = HttpResponse()
    response['HX-Trigger'] = "dataset_files_updated, dataset_archive_files_updated "
    return response


def list_files(request, dataset_id, **kwargs):
    dataset = models.Datasets.objects.get(pk=dataset_id)
    context = {'dataset': dataset}
    trigger = "dataset_files_updated from:body"
    if 'archived' in kwargs:
        files = dataset.files.filter(is_archived=True)
        context['archived'] = "true"
        trigger = "dataset_archive_files_updated from:body"
    else:
        files = dataset.files.filter(is_archived=False)

    context['files'] = files

    file_list_html = render_to_string('core/partials/table_dataset_files.html', context=context, request=request)
    soup = BeautifulSoup(file_list_html, 'html.parser')
    table = soup.find('table')
    table.attrs['hx-trigger'] = trigger

    return HttpResponse(soup)


def clear_submission_form(request, dataset_id):
    dataset = models.Datasets.objects.get(pk=dataset_id)

    form = render_to_string('core/partials/form_dataset_submission.html', context={'dataset': dataset}, request=request)
    soup = BeautifulSoup(form, 'html.parser')
    return HttpResponse(soup.find('form'))


def update_dataset_type_form(request, dataset_id):
    dataset = models.Datasets.objects.get(pk=dataset_id)

    form = DatasetSubmissionTypeForm(request.POST, instance=dataset)
    if form.is_valid():
        dataset: Datasets = form.save()

        context = {
            'csrf_token': get_token(request)  # Add CSRF token to the context
        }
        form = DatasetSubmissionTypeForm(instance=dataset)
        response = HttpResponse(render_crispy_form(form, context=context))
        response['HX-Trigger'] = "dataset_type_updated"
        return response

    return form


def dataset_type(request, dataset_id: int):
    if request.method == 'GET':
        dataset = models.Datasets.objects.get(pk=dataset_id)
        return HttpResponse(f" - {dataset.datatype.name}" if dataset.datatype else '')

    return None


def update_dataset_status_form(request, dataset_id):
    dataset = models.Datasets.objects.get(pk=dataset_id)

    form = DatasetSubmissionStatusForm(request.POST, instance=dataset)
    if form.is_valid():
        dataset: Datasets = form.save()
        notifications.send_data_status_notification(dataset)

        context = {
            'csrf_token': get_token(request)  # Add CSRF token to the context
        }
        form = DatasetSubmissionStatusForm(instance=dataset)
        response = HttpResponse(render_crispy_form(form, context=context))
        response['HX-Trigger'] = "dataset_status_updated"
        return response

    return form


def update_dataset_status(request, dataset_id):
    dataset = models.Datasets.objects.get(pk=dataset_id)

    soup = BeautifulSoup('', 'html.parser')
    soup.append(span := soup.new_tag('span', attrs={'id': "span_id_submission_status"}))
    span.attrs['hx-get'] = reverse_lazy('core:update_dataset_status', args=[dataset_id])
    span.attrs['hx-trigger'] = "dataset_status_updated from:body"
    span.attrs['hx-swap'] = "outerHTML"
    span.attrs['class'] = f'btn btn-sm {dataset.status.get_button_colour} text-black'
    span.string = dataset.status.name

    return HttpResponse(soup)


# used to clear or populate a form
def dataset_comment_form(request, dataset_id, **kwargs):
    if 'comment_id' in kwargs:
        comment_id = int(kwargs.get('comment_id'))
        comment = models.DatasetComments.objects.get(pk=comment_id)
        dataset = comment.dataset
        form = DatasetCommentsForm(dataset, request.user, instance=comment)
    else:
        dataset = models.Datasets.objects.get(pk=dataset_id)
        form = DatasetCommentsForm(dataset, request.user)

    html = render_crispy_form(form)
    return HttpResponse(html)


def dataset_comment_update(request, dataset_id, **kwargs):
    if response := redirect_if_not_authenticated(request):
        return response

    # Create a mutable copy of the POST data
    post_data = request.POST.copy()

    dataset = models.Datasets.objects.get(pk=dataset_id)
    if 'comment_id' in kwargs:
        comment_id = int(kwargs.get('comment_id'))
        dataset_comment = models.DatasetComments.objects.get(pk=comment_id)
        form = DatasetCommentsForm(dataset, request.user, post_data, instance=dataset_comment)
    else:
        form = DatasetCommentsForm(dataset, request.user, post_data)

    if form.is_valid():
        try:
            form.save()
            form = DatasetCommentsForm(dataset, request.user)
            crispy = render_crispy_form(form)
            soup = BeautifulSoup(crispy, 'html.parser')

            response = HttpResponse(soup)
            response['HX-Trigger'] = 'dataset_comment_updated'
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


def dataset_comment_list(request, dataset_id):
    dataset = models.Datasets.objects.get(pk=dataset_id)

    context = {
        'dataset': dataset,
        'user': request.user
    }
    html = render_to_string('core/partials/table_dataset_comments.html', context=context, request=request)
    return HttpResponse(html)


def dataset_comment_delete(request, dataset_id, comment_id):
    if response := redirect_if_not_authenticated(request):
        return response

    comment = models.DatasetComments.objects.get(pk=comment_id)
    comment.delete()

    return HttpResponse()


def get_add_to_archive_form(request, dataset_id, **kwargs):
    if response := redirect_if_not_authenticated(request):
        return response

    soup = BeautifulSoup('', 'html.parser')
    triggers = []
    if request.method == 'POST':
        file_ids = request.POST.getlist('dataset_files', [])
        message = request.POST.get("archive_message", "").strip() or None

        try:
            file_handler.archive_files_by_id(request.user, dataset_id, file_ids, message)
        except Exception as ex:
            alert = get_alert("div_id_archive_message", "warning", str(ex))
            soup.append(alert)
            return HttpResponse(soup)

        alert = get_alert("div_id_archive_message", "success", _("Success"))
        soup.append(alert)
        triggers.append('dataset_files_updated')
        triggers.append('dataset_archive_files_updated')
    else:
        alert = get_alert("div_id_archive_message", "danger", _("Cannot process this request as a GET request."))
        soup.append(alert)

    response = HttpResponse(soup)
    if len(triggers) > 0:
        response['HX-Trigger'] = ','.join(triggers)
    return response


def delete_files(request, dataset_id, archived, **kwargs):
    if response := redirect_if_not_superuser(request, next_page=reverse_lazy('core:dataset_submission_view', args=[dataset_id])):
        return response

    soup = BeautifulSoup('', 'html.parser')
    triggers = []
    if request.method == 'POST':
        file_ids = request.POST.getlist('dataset_files', [])
        archived_files = archived.lower() == 'true'

        try:
            file_handler.delete_files_by_id(request.user, dataset_id, file_ids, archived=(archived_files))
        except Exception as ex:
            alert = get_alert("div_id_delete_message", "warning", str(ex))
            soup.append(alert)
            return HttpResponse(soup)

        alert = get_alert("div_id_delete_message", "success", _("Success"))
        soup.append(alert)
        if archived_files:
            triggers.append('dataset_archive_files_updated')
        else:
            triggers.append('dataset_files_updated')
    else:
        alert = get_alert("div_id_delete_message", "danger", _("Cannot process this request as a GET request."))
        soup.append(alert)

    response = HttpResponse(soup)
    if len(triggers) > 0:
        response['HX-Trigger'] = ','.join(triggers)
    return response


def download_files(request, dataset_id, archived, **kwargs):
    dataset = Datasets.objects.get(pk=dataset_id)

    file_ids = request.GET.getlist('dataset_files', [])
    archived_files = archived.lower() == 'true'

    if file_ids == []:
        soup = BeautifulSoup('', 'html.parser')
        alert = get_alert("div_id_download_message", "warning", _("No files were selected for download"))
        soup.append(alert)

        return HttpResponse(soup)

    files = get_files_by_id(dataset_id, file_ids, archived_files)
    name: list[str] = [dataset.mission.name]
    if dataset.datatype:
        name.append(dataset.datatype.name)
    name.append(datetime.now().strftime('%Y%m%d%H%M%S'))

    download_filename = "_".join(name)
    dataset_path = get_current_working_path(dataset.pk)

    # Create an in-memory file-like object
    zip_buffer = io.BytesIO()

    # Create a zip file in the buffer
    with zipfile.ZipFile(zip_buffer, 'w', zipfile.ZIP_DEFLATED) as zip_file:
        for file in files:
            data_file = Path(dataset_path, file.filename)
            if data_file.exists() and data_file.is_file():
                logger.debug(data_file)
                # Add each file to the zip archive
                zip_file.write(data_file, arcname=data_file.name)

    # Set the buffer's position to the beginning
    zip_buffer.seek(0)

    # Create the HTTP response with the zip file
    response = HttpResponse(zip_buffer, content_type='application/zip')
    response['Content-Disposition'] = f'attachment; filename="{download_filename}.zip"'
    response['HX-Trigger-After-Settle'] = "clear_messages"

    return response

def update_dataset_subscribe(request, dataset_id, subscribe):
    if response := redirect_if_not_authenticated(request):
        return response

    dataset = Datasets.objects.get(pk=dataset_id)
    if subscribe.lower() == 'true':
        dataset.subscribers.add(request.user)
    else:
        dataset.subscribers.remove(request.user)

    context = { 'dataset': dataset }
    subscribe = render_to_string('core/forms/form_dataset.html#subscribe_partial', context, request)

    response = HttpResponse(subscribe)
    response['HX-Trigger'] = "dataset_subscription_updated"
    return response

urlpatterns = [
    path('dataset/<int:dataset_id>', DatasetSubmissionView.as_view(), name='dataset_submission_view'),

    path('dataset/form/clear/<int:dataset_id>', clear_submission_form, name='clear_form_dataset_submission'),

    path('dataset/type/update/<int:dataset_id>', update_dataset_type_form, name='update_dataset_type_form'),
    path('dataset/type/<int:dataset_id>', dataset_type, name='dataset_type'),

    path('dataset/status/update/<int:dataset_id>', update_dataset_status_form, name='update_dataset_status_form'),
    path('dataset/status/update/icon/<int:dataset_id>', update_dataset_status, name='update_dataset_status'),
    path('dataset/status/update/subscribe/<int:dataset_id>/<str:subscribe>', update_dataset_subscribe,
         name='update_dataset_subscribe'),

    path('dataset/files/archive/<int:dataset_id>', submit_archive_files, name='archive_dataset_files'),

    path('dataset/files/list/<int:dataset_id>', list_files, name='dataset_files_list'),
    path('dataset/files/list/<int:dataset_id>/<str:archived>', list_files, name='dataset_files_list'),

    path('dataset/files/delete/<int:dataset_id>/', delete_files, {'archived': 'false'}, name='delete_dataset_files'),
    path('dataset/files/delete/<int:dataset_id>/<str:archived>', delete_files, name='delete_dataset_files'),

    path('dataset/comment/add/<int:dataset_id>', dataset_comment_update, name='add_dataset_comment'),
    path('dataset/comment/add/<int:dataset_id>/<int:comment_id>', dataset_comment_update,
         name='update_dataset_comment'),
    path('dataset/comment/remove/<int:dataset_id>/<int:comment_id>', dataset_comment_delete,
         name='delete_dataset_comment'),
    path('dataset/comment/update/<int:dataset_id>/<int:comment_id>', dataset_comment_form, name='dataset_comment_form'),
    path('dataset/comment/list/<int:dataset_id>', dataset_comment_list, name='list_dataset_comments'),

    path('dataset/files/download/<int:dataset_id>/', download_files, {'archived': 'false'},
         name='download_dataset_files'),
]
