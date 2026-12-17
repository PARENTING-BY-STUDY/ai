from fastapi import HTTPException


class ServiceUnavailable(HTTPException):
    def __init__(self):
        super().__init__(status_code=503, detail="AI_SERVICE_UNAVAILABLE")
