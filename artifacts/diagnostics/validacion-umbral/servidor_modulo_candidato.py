"""Servidor local de un solo proceso para medir el candidato en un navegador."""

import argparse
import asyncio
from unittest.mock import patch

import torch
import uvicorn

from . import probar_segmentacion_automatica as experiment


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", required=True, type=int)
    args = parser.parse_args()
    torch.set_num_threads(6)
    adapted = experiment.GapSegmenter(experiment.masks.segmenters["adaptado"])
    with experiment.candidate_configuration(
        inspect_crop=True, exclude_floor=True, window_fronts=True, corroborate_edges=True,
        confirm_lower_lip=True, confirm_module=True, geometry_first=True, shared_lines=True,
    ):
        app, bounds, observations = experiment.agreement.prepare_analysis(adapted, interior=True)
        lock = asyncio.Lock()

        @app.middleware("http")
        async def serialize_benchmark_requests(request, call_next):
            if request.url.path != "/api/analyze":
                return await call_next(request)
            async with lock:
                observations.clear()
                response = await call_next(request)
                response.headers["X-Gondola-Validation"] = "module-shared-lines"
                return response

        with (patch.object(experiment.diag.API, "find_rail_bands", experiment.modules.geometry),
              patch.object(experiment.diag.API, "low_stock_bounds", bounds)):
            uvicorn.run(app, host="127.0.0.1", port=args.port, access_log=False)


if __name__ == "__main__":
    main()
