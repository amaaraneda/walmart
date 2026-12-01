"""API y web del prototipo. No expone un sistema de autenticación de producción."""

import asyncio
import logging
import os
import time
from contextlib import asynccontextmanager
from io import BytesIO
from pathlib import Path

from fastapi import APIRouter, Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from PIL import Image, ImageDraw, ImageOps, UnidentifiedImageError

from .model import COMPANION_WEIGHTS, VOID_CANDIDATE_WEIGHTS, Detector
from .rack_texture import verify_rack_detections
from .shelf_rails import find_rail_bands, low_stock_bounds
from .shelf_structure import describe_structure
from .validate_stock_annotations import STOCK_THRESHOLD_PERCENT
from .visual_occupancy import estimate_visual_occupancy, reconcile_occupancy


ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"
MAX_BYTES = 12 * 1024 * 1024
detector = Detector()
companion_detector = Detector(COMPANION_WEIGHTS)
void_candidate_detector = Detector(VOID_CANDIDATE_WEIGHTS, class_name="void", imgsz=512)
router = APIRouter()
logger = logging.getLogger(__name__)


def experimental_frontage_detector():
    return None


def _replenishment_preview(shelves, threshold):
    if threshold != STOCK_THRESHOLD_PERCENT:
        return None
    levels = []
    for shelf in shelves:
        maximum = shelf.get("occupancy_upper_bound_percent")
        if shelf["low_stock_candidate"] is True and maximum is not None and maximum < threshold:
            levels.append({"id": shelf["id"], "occupancy_upper_bound_percent": maximum})
    if not levels:
        return None
    return {"mode": "simulation", "recipient_role": "Reponedor",
            "threshold_percent": STOCK_THRESHOLD_PERCENT, "levels": levels}


def model_options():
    return [
        {"id": "companero", "label": "Detector de productos · Principal", "available": companion_detector.ready, "validation": companion_detector.metadata},
        {"id": "principal", "label": "Detector de productos · Comparativo (YOLO26n)", "available": detector.ready, "validation": detector.metadata},
    ]


@router.get("/api/health")
def health(request: Request):
    return {
        "status": "experimental" if companion_detector.ready else "needs_training",
        "model": "Detector de productos · Principal",
        "weights_loaded": companion_detector.ready,
        "gap_model_status": "candidate_not_validated_on_project_images",
        "occupancy_status": "experimental_frontage_estimate_requires_review",
        "void_candidate_available": void_candidate_detector.ready,
        "validation": companion_detector.metadata if companion_detector.ready else {},
        "models": model_options(),
        "model_preparation": request.app.state.model_preparation,
    }


@router.post("/api/analyze")
async def analyze(
    image: UploadFile = File(...),
    threshold: float = Form(STOCK_THRESHOLD_PERCENT),
    model_id: str = Form("companero"),
    include_void_candidates: bool = Form(False),
    experimental_frontage=Depends(experimental_frontage_detector),
):
    if model_id not in {"principal", "companero"}:
        raise HTTPException(422, "Modelo no reconocido")
    selected_detector = detector if model_id == "principal" else companion_detector
    if not selected_detector.ready:
        raise HTTPException(503, f"Faltan los pesos del modelo {model_id} en artifacts/models.")
    if include_void_candidates and not void_candidate_detector.ready:
        raise HTTPException(503, "El detector experimental de huecos aún no está disponible")
    if not 0 < threshold <= 100:
        raise HTTPException(422, "Umbral inválido")
    if image.content_type not in {"image/jpeg", "image/png", "image/webp"}:
        raise HTTPException(415, "Solo se admiten JPG, PNG o WebP")
    content = await image.read(MAX_BYTES + 1)
    if len(content) > MAX_BYTES:
        raise HTTPException(413, "Imagen demasiado grande (máximo 12 MB)")
    try:
        source = ImageOps.exif_transpose(Image.open(BytesIO(content))).convert("RGB")
        source.load()
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise HTTPException(422, "No se pudo abrir la imagen") from exc
    if max(source.size) > 8000 or min(source.size) < 64:
        raise HTTPException(422, "Resolución fuera de rango (64–8000 px)")
    try:
        boxes = selected_detector.predict(source)
        raw_detections = len(boxes)
        verifier = detector if selected_detector is companion_detector else companion_detector
        if verifier.ready:
            try:
                boxes = verify_rack_detections(source, boxes, verifier.predict)
            except Exception:
                logger.warning("No se pudo corroborar la detección de productos", exc_info=True)
        bands = find_rail_bands(source) if void_candidate_detector.ready else []
        experimental_bands = experimental_frontage(source) if experimental_frontage and void_candidate_detector.ready else []
        gap_boxes = []
        if include_void_candidates or bands or experimental_bands:
            try:
                gap_boxes = void_candidate_detector.predict(source)
            except Exception:
                if include_void_candidates:
                    raise
                logger.warning("No se pudo ejecutar el detector complementario de huecos", exc_info=True)
        void_candidates = gap_boxes if include_void_candidates else []
        product_estimate = estimate_visual_occupancy(boxes, source.width, source.height,
                                                     void_candidates if include_void_candidates else None)
        gap_levels = low_stock_bounds(bands, boxes, gap_boxes, threshold)
        if experimental_bands:
            gap_levels.extend(low_stock_bounds(experimental_bands, boxes, gap_boxes, threshold, rectify=True))
        occupancy = reconcile_occupancy(product_estimate, gap_levels, threshold)
        decisions = sum(shelf["low_stock_candidate"] is not None for shelf in occupancy["shelves"])
        structures = describe_structure(source) if decisions < 2 else []
    except Exception as exc:
        raise HTTPException(500, f"Error del detector: {type(exc).__name__}") from exc
    # Las fotos del proyecto describen productos, no el área útil ni huecos reales.
    # El detector de huecos externo sólo genera candidatos para revisión.
    annotated = source.copy()
    draw = ImageDraw.Draw(annotated)
    line_width = max(2, round(source.width / 700))
    high_confidence = 0
    for box in boxes:
        if box.confidence >= .5:
            high_confidence += 1
        draw.rectangle((box.x1, box.y1, box.x2, box.y2), outline="#26bd8d" if box.confidence >= .5 else "#e6a828", width=line_width)
    for box in void_candidates:
        draw.rectangle((box.x1, box.y1, box.x2, box.y2), outline="#e03845", width=line_width + 1)
    for structure in structures:
        outline = structure["outline"]
        draw.line([*outline, outline[0]], fill="#b980f2", width=line_width + 1)
        x, y = outline[0]
        draw.text((x + 5, y + 5), f"E{structure['id']}", fill="#ffffff",
                  stroke_width=2, stroke_fill="#35224a")
    for shelf in occupancy["shelves"]:
        region = shelf["region"]
        bound = shelf.get("occupancy_upper_bound_percent")
        percent = shelf["occupancy_percent"]
        label_x, label_y = region["left"], region["top"]
        if bound is not None:
            outline = shelf["outline"]
            draw.line([*outline, outline[0]], fill="#1186ce", width=line_width + 2)
            label_x, label_y = outline[0]
            label = f"hasta {bound:.1f}%"
        else:
            draw.rectangle((region["left"], region["top"], region["right"], region["bottom"]),
                           outline="#1186ce", width=line_width + 2)
            label = f"{percent:.1f}% estimado" if percent is not None else "sin confirmar"
        draw.text((label_x + 5, label_y + 5),
                  f"Nivel {shelf['id']}: {label}",
                  fill="#ffffff", stroke_width=2, stroke_fill="#0b4264")
    buffer = BytesIO()
    annotated.save(buffer, format="JPEG", quality=82)
    import base64

    return {
        "image_size": {"width": source.width, "height": source.height},
        "occupancy_percent": occupancy["occupancy_percent"],
        "empty_percent": round(100 - occupancy["occupancy_percent"], 1) if occupancy["occupancy_percent"] is not None else None,
        "empty_regions": [],
        "shelves": occupancy["shelves"],
        "structural_shelves": structures,
        "threshold_percent": threshold,
        "threshold_applied": False,
        "low_stock_alert": None,
        "low_stock_candidate": any(shelf["low_stock_candidate"] is True for shelf in occupancy["shelves"]),
        "replenishment_preview": _replenishment_preview(occupancy["shelves"], threshold),
        "frontage_mode": "perspective_validation" if experimental_frontage else "standard",
        "detections": len(boxes),
        "visible_detections": len(boxes),
        "rack_texture_rejected": raw_detections - len(boxes),
        "high_confidence_detections": high_confidence,
        "product_detections": [{"left": round(box.x1), "top": round(box.y1), "right": round(box.x2), "bottom": round(box.y2), "confidence": round(box.confidence, 3)} for box in boxes],
        "void_candidate_detections": len(void_candidates),
        "void_candidate_requested": include_void_candidates,
        "void_candidate_regions": [{"left": round(box.x1), "top": round(box.y1), "right": round(box.x2), "bottom": round(box.y2), "confidence": round(box.confidence, 3)} for box in void_candidates],
        "review_required": True,
        "method": occupancy["reason"],
        "empty_region_method": "complement_of_product_frontage_projection"
        if occupancy["occupancy_percent"] is not None else None,
        "model_id": model_id,
        "model": "Detector de productos · Comparativo (YOLO26n)" if model_id == "principal" else "Detector de productos · Principal",
        "validation": selected_detector.metadata,
        "annotated_image": "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode("ascii"),
        "note": "El promedio usa los niveles con estimación puntual de frente ocupado. Un nivel con evidencia de hueco amplio muestra un máximo estimado por separado. La alerta operativa sigue desactivada.",
    }


@router.get("/")
def index():
    return FileResponse(FRONTEND / "index.html")


@router.get("/{filename}")
def static_file(filename: str):
    if filename not in {"app.js", "styles.css", "favicon.svg"}:
        raise HTTPException(404)
    return FileResponse(FRONTEND / filename)


def _prepare_detector(model):
    image = Image.new("RGB", (model.imgsz, model.imgsz), "#727272")
    model.predict(image)


async def _prepare_models(application):
    started = time.perf_counter()
    prepared, failures = [], []
    for label, model in (("companero", companion_detector), ("huecos", void_candidate_detector), ("principal", detector)):
        if not model.ready:
            failures.append(label)
            continue
        try:
            await asyncio.to_thread(_prepare_detector, model)
            prepared.append(label)
        except Exception:
            logger.warning("No se pudo preparar el detector %s", label, exc_info=True)
            failures.append(label)
    application.state.model_preparation = {
        "state": "degraded" if failures else "ready", "prepared": prepared,
        "failures": failures, "seconds": round(time.perf_counter() - started, 3),
    }


@asynccontextmanager
async def _with_model_preparation(application):
    application.state.model_preparation = {"state": "preparing"}
    task = asyncio.create_task(_prepare_models(application))
    try:
        yield
    finally:
        await task


def create_app(*, experimental_frontage=None, prepare_models=None):
    if prepare_models is None:
        prepare_models = os.getenv("GONDOLA_PREPARE_MODELS") == "1"
    application = FastAPI(title="Góndola Visión MVP", version="0.1.0",
                          lifespan=_with_model_preparation if prepare_models else None)
    application.state.model_preparation = {"state": "preparing" if prepare_models else "deferred"}
    application.include_router(router)
    if experimental_frontage is not None:
        application.dependency_overrides[experimental_frontage_detector] = lambda: experimental_frontage
    return application


app = create_app()
