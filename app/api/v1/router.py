from fastapi import APIRouter, Depends

from app.api.deps import require_service_token
from app.api.v1 import chat, concept, concept_graph, document, festival, grading, learning

router = APIRouter(dependencies=[Depends(require_service_token)])
for module in (document, concept, concept_graph, learning, festival, chat, grading):
    router.include_router(module.router)
