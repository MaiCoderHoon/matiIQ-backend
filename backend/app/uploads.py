from fastapi import HTTPException, UploadFile

# A phone photo the app has scaled down is well under 1 MB, and a minute of
# 16 kHz speech is about 2 MB.
MAX_UPLOAD_BYTES = 8 * 1024 * 1024


async def read_upload(upload: UploadFile, *, empty: str) -> bytes:
    """The uploaded bytes. 400 with [empty] for none, 413 for too many."""
    data = await upload.read(MAX_UPLOAD_BYTES + 1)
    if not data:
        raise HTTPException(status_code=400, detail=empty)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="The file is larger than 8 MB")
    return data
