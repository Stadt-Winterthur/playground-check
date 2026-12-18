"""Stable, safe Infomail failures shared by API and browser presentation."""
from enum import Enum
import smtplib

from .mail_service import MailAttachmentError, MailConfigurationError, MailConnectionError, MailConnectionTimeout


class MailFailure(Enum):
    NO_ASSIGNEE = (400, "Bitte weisen Sie dem Mangel zuerst eine zuständige Person zu und speichern Sie die Änderung.")
    INACTIVE_ASSIGNEE = (400, "Die zugewiesene Person ist nicht mehr verfügbar oder inaktiv. Bitte prüfen Sie die Zuständigkeit.")
    INVALID_ADDRESS = (400, "Die zuständige Person hat keine gültige E-Mail-Adresse. Bitte prüfen Sie die Benutzerangaben.")
    DEFECT_MISSING = (404, "Mangel nicht gefunden.")
    DEVICE_MISSING = (404, "Das zugehörige Spielgerät fehlt. Die Infomail kann nicht erstellt werden.")
    INVALID_ATTACHMENT = (400, "Ein Mängelfoto ist ungültig. Bitte prüfen oder ersetzen Sie die Fotos.")
    LARGE_ATTACHMENT = (413, "Ein Mängelfoto ist zu gross (maximal 10 MiB). Bitte ersetzen Sie es durch ein kleineres Foto.")
    MESSAGE_TOO_LARGE = (413, "Die Infomail ist für den Mailserver zu gross. Bitte prüfen Sie die Fotoanhänge.")
    RELAY_DENIED = (502, "Der Mailserver erlaubt den Versand derzeit nicht. Die Infomail wurde nicht versendet. Bitte wenden Sie sich an den Support.")
    RECIPIENT_REFUSED = (502, "Der Mailserver hat die Empfängeradresse abgelehnt. Bitte prüfen Sie die Adresse oder wenden Sie sich an den Support.")
    CONNECTION = (502, "Der Mailserver ist derzeit nicht erreichbar. Bitte versuchen Sie es später erneut.")
    CONNECTION_TIMEOUT = (504, "Der Mailserver antwortet nicht rechtzeitig. Die Infomail wurde nicht versendet. Bitte versuchen Sie es später erneut.")
    CONFIGURATION = (500, "Der E-Mail-Versand ist derzeit nicht verfügbar. Bitte wenden Sie sich an den Support.")
    REJECTED = (502, "Der Mailserver hat die Infomail abgelehnt. Bitte wenden Sie sich an den Support.")
    TIMEOUT = (504, "Der Mailserver antwortet nicht rechtzeitig. Ob die Infomail versendet wurde, ist unklar. Bitte prüfen Sie den Versand mit der zuständigen Person, bevor Sie erneut senden.")
    UNCERTAIN = (502, "Die Verbindung zum Mailserver wurde unterbrochen. Ob die Infomail versendet wurde, ist unklar. Bitte prüfen Sie den Versand mit der zuständigen Person, bevor Sie erneut senden.")
    ACCEPTED_NOT_RECORDED = (500, "Der Mailserver hat die Infomail angenommen, aber der Versandstatus konnte nicht zuverlässig gespeichert oder angezeigt werden. Bitte senden Sie nicht erneut und wenden Sie sich an den Support.")
    ASSIGNMENT_CHANGED = (409, "Der Mailserver hat die Infomail angenommen, aber die Zuständigkeit wurde zwischenzeitlich geändert. Bitte prüfen Sie den Versandstatus, bevor Sie erneut senden.")
    PREPARATION = (500, "Die Infomail konnte nicht vorbereitet werden. Bitte versuchen Sie es später erneut oder wenden Sie sich an den Support.")
    UNKNOWN = (500, "Der Versandstatus der Infomail ist unklar. Bitte prüfen Sie den Versand mit der zuständigen Person, bevor Sie erneut senden.")
    SESSION = (401, "Ihre Sitzung ist abgelaufen. Bitte melden Sie sich erneut an.")
    FORBIDDEN = (403, "Keine Berechtigung.")

    @property
    def status(self):
        return self.value[0]

    @property
    def message(self):
        return self.value[1]


def classify_delivery_error(exc):
    if isinstance(exc, MailAttachmentError):
        return MailFailure.LARGE_ATTACHMENT
    if isinstance(exc, MailConfigurationError):
        return MailFailure.CONFIGURATION
    if isinstance(exc, MailConnectionTimeout):
        return MailFailure.CONNECTION_TIMEOUT
    if isinstance(exc, MailConnectionError):
        return MailFailure.CONNECTION
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        for code, detail in exc.recipients.values():
            if code == 554 and b"relay access denied" in (
                    detail if isinstance(detail, bytes) else str(detail).encode()).lower():
                return MailFailure.RELAY_DENIED
        return MailFailure.RECIPIENT_REFUSED
    if isinstance(exc, (smtplib.SMTPDataError, smtplib.SMTPSenderRefused, smtplib.SMTPHeloError, smtplib.SMTPAuthenticationError)):
        if exc.smtp_code == 552:
            return MailFailure.MESSAGE_TOO_LARGE
        return MailFailure.REJECTED
    if isinstance(exc, TimeoutError) or (
            isinstance(exc, smtplib.SMTPServerDisconnected)
            and isinstance(exc.__cause__ or exc.__context__, TimeoutError)):
        return MailFailure.TIMEOUT
    if isinstance(exc, (OSError, smtplib.SMTPException)):
        return MailFailure.UNCERTAIN
    return MailFailure.UNKNOWN


def gui_mail_message(status, body):
    # Never display an arbitrary exception, proxy/API response, or recipient.
    if status == 401:
        return MailFailure.SESSION.message
    if status == 403:
        return MailFailure.FORBIDDEN.message
    for failure in MailFailure:
        if body == failure.message.encode("utf-8") and (
                status == failure.status or status == 503 and failure in {
                    MailFailure.PREPARATION, MailFailure.ACCEPTED_NOT_RECORDED}):
            return failure.message
    return MailFailure.UNKNOWN.message
