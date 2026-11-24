"""JSON-статус фоновых заданий для polling из интерфейса."""

from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.http import require_GET

from shop.models import TrainingJob
from shop.permissions import role_required


@require_GET
@role_required("manager", "admin")
def job_status(request, pk: int):
    job = get_object_or_404(TrainingJob, pk=pk)
    return JsonResponse(
        {
            "id": job.pk,
            "kind": job.kind,
            "status": job.status,
            "status_label": job.get_status_display(),
            "is_finished": job.is_finished,
            "run_id": job.run_id,
            "error": job.error_message,
            "created_at": job.created_at.isoformat(),
            "started_at": job.started_at.isoformat() if job.started_at else None,
            "finished_at": job.finished_at.isoformat() if job.finished_at else None,
        }
    )
