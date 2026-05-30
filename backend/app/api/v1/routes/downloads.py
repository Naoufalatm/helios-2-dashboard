from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse

from app.schemas.downloads import DownloadJobList, DownloadRequest
from app.services.downloads_service import download_service

router = APIRouter(prefix="/downloads", tags=["downloads"])


@router.get("/jobs", response_model=DownloadJobList)
def list_jobs(
    family: str | None = Query(default=None),
    state: str | None = Query(default=None),
    date_from: datetime | None = Query(default=None),
    date_to: datetime | None = Query(default=None),
    type: str | None = Query(default=None),
    licence_state: str | None = Query(default=None),
):
    return DownloadJobList(
        jobs=download_service.list_jobs(
            family=family,
            state=state,
            date_from=date_from,
            date_to=date_to,
            job_type=type,
            licence_state=licence_state,
        )
    )


@router.post("/jobs")
def create_job(request: DownloadRequest):
    try:
        return download_service.create_job(request)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Product not found") from exc


@router.post("/request")
def request_download(request: DownloadRequest):
    try:
        return download_service.request_download(request)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Product not found") from exc


@router.get("/jobs/{job_id}")
def get_job(job_id: str):
    try:
        return download_service.get_job(job_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Job not found") from exc


@router.get("/jobs/{job_id}/outputs/{output_id}/download")
def download_job_output(job_id: str, output_id: str):
    try:
        path, output = download_service.get_output_path(job_id, output_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Output not found") from exc

    return FileResponse(
        path=path,
        filename=output.filename,
        media_type=output.content_type,
    )
