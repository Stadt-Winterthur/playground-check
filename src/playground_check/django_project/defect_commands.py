"""Native DRF-facing defect writes, pictures and mail delivery.

Keep the existing PostgreSQL repositories, response contracts, TID allocation
and SMTP transaction boundary; do not dispatch via legacy HTTP handlers.
"""
from __future__ import annotations

from playground_check.business_time import local_now, local_today

import logging
from datetime import date, datetime

from playground_check import domain_support as service
from playground_check.http import Response
from playground_check.mail_service import MailAttachment, MailConfigurationError, compose_defect_mail, deliver
from playground_check.mail_errors import MailFailure, classify_delivery_error

from .api_wire import to_http_response, to_legacy_request
from .operation_errors import operation_errors, server_error
from .api_input import object_body, mapping
from .uploads import is_multipart, multipart_parts, image_file, UploadTooLarge


def _authorized(request, *, read_body=True, **params):
    legacy = to_legacy_request(request, read_body=read_body, **params)
    user, error = service.require_user(legacy)
    if user and "fid" in user and user["fid"] is None and error is None:
        error = Response.text("Keine Berechtigung.", 403)
    return legacy, user, to_http_response(error) if error is not None else None


def _respond(result):
    return to_http_response(result)


@operation_errors()
def update_defect(request):
    legacy, user, denied = _authorized(request)
    if denied is not None:
        return denied
    body = object_body(legacy,
        strings=('defectDescription', 'defectComment', 'assignmentComment', 'assignmentStatus', 'dateDone', 'dateAssignmentCreated'),
        integers=('tid', 'playdeviceFid', 'priority', 'defectsResponsibleBodyId', 'responsibleUserFid'),
        dates=('dateDone', 'dateAssignmentCreated'))
    if not body:
        return _respond(Response.json({"errorMessage": "SPK-4"}))
    if not service._priority_two_fields_complete(body):
        return _respond(Response.json({"errorMessage": "SPK-10"}))
    responsible = service.defect_write_rules.responsible_user_fid(body)
    date_done = service._date_value(body.get("dateDone"))
    with service.connect() as db:
        current = service.defect_write_repository.current_responsible(db, body.get("tid"))
        if not current:
            return _respond(Response.json({"errorMessage": "SPK-3"}))
        expected_version = body.get("expectedVersion")
        if expected_version and str(expected_version) != str(current.get("record_version")):
            return _respond(Response.json({"errorMessage": "SPK-14"}, 409))
        (new_responsible, assignment_changed, status, created, comment) = (
            service.defect_write_rules.update_assignment_fields(
                body, current.get("responsible_user_fid"), parse_date=service._date_value,
            )
        )
        service.defect_write_repository.update_defect(
            db, body, date_done, service.defect_write_rules.responsible_body_id(body),
            new_responsible, status, created, comment,
            user["fid"] if date_done else None,
        )
        service._record_assignment_change(
            db, int(body.get("tid")), user, current.get("responsible_user_fid"), new_responsible,
        )
    return _respond(Response.json({"errorMessage": ""}))


@operation_errors()
def create_defect(request):
    legacy, user, denied = _authorized(request)
    if denied is not None:
        return denied
    body = object_body(legacy,
        strings=('defectDescription', 'defectComment', 'assignmentComment', 'assignmentStatus', 'dateDone', 'dateAssignmentCreated'),
        integers=('tid', 'playdeviceFid', 'priority', 'defectsResponsibleBodyId', 'responsibleUserFid'),
        dates=('dateDone', 'dateAssignmentCreated'))
    body.pop("done", None)
    if not body.get("defectDescription"):
        return _respond(Response.json(body))
    if not service._priority_two_fields_complete(body):
        body["errorMessage"] = "SPK-10"
        return _respond(Response.json(body))
    responsible = service.defect_write_rules.responsible_user_fid(body)
    date_done = local_today() if body.get("dateDone") is not None else None
    with service.connect() as db:
        row = service.defect_write_repository.insert_defect(
            db, body, user, date_done, responsible,
            service.defect_write_rules.responsible_body_id(body),
            local_now() if responsible > 0 else None,
        )
        if responsible > 0:
            service._record_assignment_change(db, int(row["tid"]), user, None, responsible)
        body["assignmentHistory"] = service._assignment_history(db, int(row["tid"]))
    body["tid"] = row["tid"]
    body.setdefault("errorMessage", "")
    return _respond(Response.json(body))


@operation_errors()
def get_defect_picture(request, tid: int):
    legacy = to_legacy_request(request, tid=tid)
    # Original dry-run behavior intentionally bypasses authentication and DB.
    if service._bool(legacy.query.get("dryRun")):
        return _respond(Response(b"", 200, "application/json; charset=utf-8"))
    _, error = service.require_user(legacy)
    if error is not None:
        return _respond(error)
    with service.connect() as db:
        row = service.remaining_reads_repository.defect_picture(
            db, tid, service._bool(legacy.query.get("thumb")),
        )
    if not row or row["value"] is None:
        return _respond(Response.text("Kein Bild vorhanden.", 404))
    data, mime = service._decode_image(row["value"])
    return _respond(Response.file(data, mime) if data else Response.text("Kein Bild vorhanden.", 404))


@operation_errors()
def put_defect_picture(request, tid: int):
    legacy, _, denied = _authorized(request, read_body=not is_multipart(request), tid=tid)
    if denied is not None:
        return denied
    if service._image_request_too_large(legacy):
        return _respond(Response.text("Bild-Upload ist zu gross.", 413))
    if is_multipart(request):
        body, files = multipart_parts(request, {'picture', 'thumbnail'})
        mapping(body, booleans=('afterFixing',), integers=('replaceTid',))
        picture = image_file(files.get('picture'))
        thumbnail = image_file(files['thumbnail']) if files.get('thumbnail') else picture
    else:
        body = object_body(legacy, strings=('base64StringPicture', 'base64StringPictureThumb'), booleans=('afterFixing',), integers=('replaceTid',))
        picture = body.get('base64StringPicture') or ''
        thumbnail = body.get('base64StringPictureThumb') or ''
        for value in (picture, thumbnail):
            error = service._image_upload_error(value)
            if error:
                if error == 'Bild ist zu gross (maximal 10 MiB).':
                    raise UploadTooLarge()
                return _respond(Response.text(error, 400))
    raw_replace_tid = body.get('replaceTid')
    try:
        replace_tid = int(raw_replace_tid) if raw_replace_tid not in (None, '') else None
    except (ValueError, TypeError):
        return _respond(Response.text('Ungültige Foto-ID.', 400))
    if replace_tid is not None and not 0 < replace_tid < 2**31:
        return _respond(Response.text('Ungültige Foto-ID.', 400))
    with service.connect() as db:
        if service._bool(body.get("afterFixing")) and replace_tid is None:
            # Lock the defect during the check and insert to prevent concurrent reopening.
            completion = db.execute(
                'SELECT fid_erledigung AS done_by FROM "wgr_sp_insp_mangel" WHERE tid=%s FOR UPDATE',
                (tid,),
            ).fetchone()
            if completion is None:
                return _respond(Response.text("Mangel nicht gefunden.", 404))
            if completion["done_by"] is None:
                return _respond(Response.text(
                    "Fotos nach Mangelbeseitigung sind erst nach gespeicherter Erledigung erlaubt.", 409,
                ))
        try:
            row = service.picture_write_repository.save_defect_picture(
                db, tid, picture, thumbnail, service._bool(body.get('afterFixing')),
                replace_tid=replace_tid,
            )
        except service.picture_write_repository.DefectPhotoLimitError as exc:
            return _respond(Response.text(str(exc), 409))
        except service.picture_write_repository.DefectPhotoTargetError as exc:
            return _respond(Response.text(str(exc), 404))
    return _respond(Response.json({"tid": row["tid"]}) if row else Response(b"", 400))


@operation_errors()
def delete_defect_picture(request, tid: int):
    legacy, _, denied = _authorized(request, tid=tid)
    if denied is not None:
        return denied
    body = object_body(legacy, integers=('photoTid',), booleans=('afterFixing',))
    photo_tid = body.get('photoTid')
    if not isinstance(photo_tid, int) or isinstance(photo_tid, bool) or not 0 < photo_tid < 2**31:
        return _respond(Response.text('Ungültige Foto-ID.', 400))
    if not isinstance(body.get('afterFixing'), bool):
        return _respond(Response.text('Ungültige Foto-Kategorie.', 400))
    with service.connect() as db:
        removed = service.picture_write_repository.delete_defect_picture(
            db, tid, photo_tid, body['afterFixing'],
        )
    return _respond(Response.json({'deleted': True}) if removed else Response.text('Foto nicht gefunden.', 404))


def _mail_failure(failure):
    return _respond(Response.text(failure.message, failure.status))


@operation_errors(lambda: _mail_failure(MailFailure.PREPARATION))
def send_info_mail(request, tid: int):
    _, user, denied = _authorized(request, tid=tid)
    if denied is not None:
        return denied
    logger = logging.getLogger(__name__)
    try:
        with service.connect() as db:
            row = service.mail_repository.defect(db, tid)
            if not row:
                return _mail_failure(MailFailure.DEFECT_MISSING)
            responsible_fid = row.get("responsible_user_fid")
            if not responsible_fid or responsible_fid < 1:
                return _mail_failure(MailFailure.NO_ASSIGNEE)
            recipient = service.mail_repository.recipient(db, responsible_fid)
            if not recipient or not recipient.get("active"):
                return _mail_failure(MailFailure.INACTIVE_ASSIGNEE)
            if not recipient.get("email") or not service._valid_mail_address(recipient["email"]):
                return _mail_failure(MailFailure.INVALID_ADDRESS)
            device_row = service.mail_repository.device(db, row["playdevice_fid"])
            if not device_row:
                return _mail_failure(MailFailure.DEVICE_MISSING)
            pictures = service.mail_repository.pictures(db, tid)
            attachments = []
            for index, picture in enumerate(pictures, 1):
                data, mime = service._decode_image(picture.get("picture"))
                if not data or mime not in service.ALLOWED_IMAGE_MIME_TYPES or service._mime(data) != mime:
                    logger.warning("Invalid Infomail attachment: defect=%s photo=%s", tid, picture.get("tid"))
                    return _mail_failure(MailFailure.INVALID_ATTACHMENT)
                ext = {"image/jpeg": "jpg", "image/png": "png", "image/gif": "gif", "image/webp": "webp"}[mime]
                attachments.append(MailAttachment(f"Mangel-{tid}-Foto-{index}.{ext}", mime, data))
            message = compose_defect_mail(row, device_row, recipient, user, attachments)
            recipient_fid = recipient["fid"]
    except MailConfigurationError as exc:
        failure = classify_delivery_error(exc)
        logger.exception("Infomail preparation failed: defect=%s reason=%s", tid, failure.name)
        return _mail_failure(failure)
    except Exception as exc:
        return server_error(exc, _mail_failure(MailFailure.PREPARATION), operation=f"send_info_mail preparation defect={tid}")

    # SMTP is outside the database transaction; never mark a refused/uncertain
    # transmission as sent. After acceptance, never suggest a blind retry.
    try:
        deliver(message, recipient["email"])
    except Exception as exc:
        failure = classify_delivery_error(exc)
        logger.exception("Infomail delivery failed: defect=%s reason=%s", tid, failure.name)
        return _mail_failure(failure)

    try:
        with service.connect() as db:
            affected = service.mail_repository.mark_sent(db, tid, recipient["name"], recipient_fid)
            if affected != 1:
                logger.error("Infomail accepted but assignment changed: defect=%s affected=%s", tid, affected)
                return _mail_failure(MailFailure.ASSIGNMENT_CHANGED)
            updated = service.mail_repository.defect(db, tid)
            if not updated:
                raise RuntimeError("Defect missing after mail status update")
            result = service._defect_dict(db, updated)
        return _respond(Response.json(result))
    except Exception as exc:
        return server_error(exc, _mail_failure(MailFailure.ACCEPTED_NOT_RECORDED), operation=f"send_info_mail accepted defect={tid}")
