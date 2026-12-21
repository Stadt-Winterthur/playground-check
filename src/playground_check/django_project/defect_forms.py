"""Pure defect form validation and presentation; no requests, SQL or writes."""


class DefectFormError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def defect_update_payload(previous, form, now):
    description = (form.get("description") or "").strip()
    comment = (form.get("defect_comment") or "").strip()
    if not description or len(description) > 255 or len(comment) > 255:
        raise DefectFormError("Beschrieb erforderlich; Beschrieb und Bemerkung maximal 255 Zeichen.")
    try:
        priority = int(form.get("priority") or 0)
        body_id = int(form.get("body_id") or -1)
        person_id = int(form.get("person_id") or -1)
    except (TypeError, ValueError) as exc:
        raise DefectFormError("Ungültige Eingabe.") from exc
    if priority not in {0, 1, 2, 3} or body_id not in {-1, 1, 2, 3} or person_id < -1:
        raise DefectFormError("Ungültige Dringlichkeit oder Zuständigkeit.")
    if priority == 2 and (body_id < 1 or person_id < 1):
        raise DefectFormError("Bei Dringlichkeit B sind Zuständigkeit und Person erforderlich.")
    done = form.get("done") == "on"
    payload = {
        "tid": previous["tid"], "playdeviceFid": previous["playdevice_fid"],
        "expectedVersion": form.get("record_version") or None,
        "defectDescription": description, "defectComment": comment,
        "priority": priority, "defectsResponsibleBodyId": body_id,
        "responsibleUserFid": person_id,
        "assignmentStatus": previous.get("assignment_status") or "",
        "dateAssignmentCreated": (previous.get("assignment_created").isoformat()
                                   if previous.get("assignment_created") else None),
        "assignmentComment": previous.get("assignment_comment") or "",
        "dateDone": ((previous.get("date_done") or now).isoformat()
                     if done else None),
    }
    return payload


def defect_edit_context(data, users, form_values=None):
    data = dict(data)
    if form_values is not None:
        data.update(defectDescription=form_values.get("description", ""),
                    defectComment=form_values.get("defect_comment", ""),
                    done=form_values.get("done") == "on")
        for key, field in (("priority", "priority"), ("defectsResponsibleBodyId", "body_id"), ("responsibleUserFid", "person_id")):
            try:
                data[key] = int(form_values.get(field) or -1)
            except (ValueError, TypeError):
                pass
    assigned_user = next((u for u in users if u["fid"] == data["responsibleUserFid"]), None)
    if assigned_user:
        assigned_name = " ".join(filter(None, [assigned_user.get("first_name"), assigned_user.get("last_name")]))
    else:
        assigned_name = "Nicht zugewiesen" if data["responsibleUserFid"] < 1 else f"FID {data['responsibleUserFid']}"
    return {"defect": data, "users": users, "assigned_name": assigned_name,
            "inactive_assignee": data["responsibleUserFid"] > 0 and not assigned_user}


def _event_date(value):
    """Transfer timestamps are local Winterthur time; do not invent a time for dates."""
    from datetime import date, datetime
    from playground_check.business_time import BUSINESS_ZONE

    if isinstance(value, datetime):
        return value.astimezone(BUSINESS_ZONE).replace(tzinfo=None) if value.tzinfo else value
    return value if isinstance(value, date) else None


def defect_detail_presentation(saved, can_respond=False):
    """Read-only presentation of the stored state, not a workflow transition.

    No deadline, follow-up inspection, notification obligation or closure rule
    is derived from urgency. The available actions remain unchanged.
    """
    from datetime import date, datetime, time

    fid = saved.get("responsibleUserFid") or -1
    status = saved.get("assignmentStatus") or ""
    if saved.get("done"):
        step = ("Mangel erledigt", "Der Mangel ist als erledigt gespeichert.", "")
    elif fid < 1:
        step = ("Zuständigkeit prüfen", "Es ist keine verantwortliche Person zugewiesen.", "defect-assignment-title")
    elif status == "abgelehnt":
        step = ("Zuständigkeit prüfen", "Der Auftrag wurde abgelehnt.", "defect-assignment-title")
    elif status == "zugewiesen":
        if can_respond:
            step = ("Auftrag beantworten", "Sie können die Zuweisung annehmen oder ablehnen.", "defect-decision-title")
        else:
            step = ("Auftragsantwort prüfen", "Der Auftrag ist zugewiesen, aber noch nicht angenommen.", "defect-assignment-title")
    elif status == "angenommen":
        step = ("Bearbeitungsstand prüfen", "Der Auftrag wurde angenommen. Die Erledigung kann dokumentiert werden, sobald der Mangel behoben ist.", "defect-completion-title")
    else:
        step = ("Auftragsstatus prüfen", "Der Auftragsstatus ist nicht eindeutig.", "defect-assignment-title")

    events = []

    def add(kind, label, when, **details):
        when = _event_date(when)
        events.append({"kind": kind, "label": label, "when": when,
                       "has_time": isinstance(when, datetime), **details})

    def sort_key(event):
        when = event["when"]
        if isinstance(when, datetime):
            return when
        if isinstance(when, date):
            return datetime.combine(when, time.min)
        return datetime.min

    def person(name, person_fid):
        if name:
            return name
        return f"FID {person_fid}" if person_fid and person_fid > 0 else ""

    history = saved.get("assignmentHistory") or []
    for change in history:
        add("assignment", "Zuweisung geändert", change.get("changedAt"),
            previous=person(change.get("previousUserName"), change.get("previousUserFid")),
            new=person(change.get("newUserName"), change.get("newUserFid")),
            actor=person(change.get("changedByName"), change.get("changedByFid")))
    # The current assignment timestamp is a fallback for old records without a
    # matching latest history entry. Do not count both as separate events.
    latest = max(history, key=lambda h: sort_key({"when": _event_date(h.get("changedAt"))}), default={})
    if (fid > 0 and saved.get("dateAssignmentCreated")
            and latest.get("newUserFid") != fid):
        add("assigned", "Aktuelle Zuweisung", saved["dateAssignmentCreated"])
    if status == "angenommen" and saved.get("dateAssignmentAccepted"):
        add("accepted", "Auftrag angenommen", saved["dateAssignmentAccepted"])
    if status == "abgelehnt" and saved.get("dateAssignmentRejected"):
        add("rejected", "Auftrag abgelehnt", saved["dateAssignmentRejected"])
    if saved.get("infoMailSentAt"):
        add("mail", "Letzter dokumentierter Mailversand", saved["infoMailSentAt"],
            recipient=saved.get("infoMailRecipientName"))
    if saved.get("done") and saved.get("dateDone"):
        add("done", "Mangel erledigt", saved["dateDone"], actor=saved.get("doneByName"))
    if saved.get("dateCreation"):
        add("created", "Mangel erfasst", saved["dateCreation"], actor=saved.get("createdByName"))
    events.sort(key=sort_key, reverse=True)
    return {"next_step": {"label": step[0], "detail": step[1], "anchor": step[2]},
            "defect_events": events}
