"""Optional Redis Queue worker. Enqueue references only, never document contents."""
import os


def enqueue(document_id, owner, started):
    from redis import Redis
    from rq import Queue
    from rq.serializers import JSONSerializer

    with Redis.from_url(os.environ["OCR_QUEUE_URL"], socket_timeout=3,
                        socket_connect_timeout=2) as connection:
        queue = Queue("verification", connection=connection, serializer=JSONSerializer)
        queue.enqueue(run_verification, document_id, str(owner), started,
                      job_timeout=400, ttl=420, result_ttl=0, failure_ttl=3600)


def run_verification(document_id, owner, started):
    from app.utils.supabase_client import get_supabase_client, safe_data
    from app.routers.documents import _owned_path, _resolve_doc_type
    from app.services.ocr_service import process_document_ocr
    from app.services.ocr_worker import extract_in_worker

    row = safe_data(get_supabase_client().table("documents").select("*")
                    .eq("id", document_id).eq("user_id", owner)
                    .eq("verification_started_at", started).eq("status", "processing")
                    .maybe_single().execute())
    if not row:
        return
    path = _owned_path(row, owner)
    if not path:
        raise ValueError("Invalid document location")
    category = _resolve_doc_type(row.get("doc_type"), row.get("document_category"))
    process_document_ocr(document_id, owner, path, row["file_type"], category, started, extract_in_worker)


if __name__ == "__main__":
    from redis import Redis
    from rq import Worker
    from rq.serializers import JSONSerializer

    Worker(["verification"], connection=Redis.from_url(os.environ["OCR_QUEUE_URL"]),
           serializer=JSONSerializer, log_job_description=False).work()
