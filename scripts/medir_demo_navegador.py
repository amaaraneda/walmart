"""Mide el recorrido real desde adjuntar una foto hasta su resultado en la demo."""

import argparse
import hashlib
import json
import os
import platform
import socket
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from statistics import median, quantiles
from urllib.error import URLError
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_EDGE = Path(os.environ.get('PROGRAMFILES(X86)', r'C:\Program Files (x86)')) / 'Microsoft/Edge/Application/msedge.exe'


def wait_for_server(process, url):
    limit = time.monotonic() + 45
    while time.monotonic() < limit:
        if process.poll() is not None:
            raise RuntimeError(f'El proceso de la demo terminó con código {process.returncode}')
        try:
            with urlopen(url + '/api/health', timeout=1) as response:
                if not json.load(response)['weights_loaded']:
                    raise RuntimeError('La demo no tiene los pesos del detector principal')
                return
        except URLError:
            time.sleep(.2)
    raise RuntimeError('La demo no quedó disponible dentro de 45 segundos')


@contextmanager
def local_server(port, *, perspective_candidate=False, module_candidate=False, prepare_models=False):
    with socket.socket() as probe:
        probe.settimeout(.25)
        if probe.connect_ex(('127.0.0.1', port)) == 0:
            raise RuntimeError(f'El puerto {port} ya está en uso, usa --port con otro número')
    url = f'http://127.0.0.1:{port}'
    environment = {**os.environ, 'OMP_NUM_THREADS': '6',
                   'GONDOLA_PREPARE_MODELS': '1' if prepare_models else '0'}
    started = time.perf_counter()
    server_app = 'backend.validation_app:app' if perspective_candidate else 'backend.app:app'
    command = ['uvicorn', server_app, '--host', '127.0.0.1', '--port', str(port), '--no-access-log']
    if module_candidate:
        command = ['artifacts.diagnostics.validacion-umbral.servidor_modulo_candidato', '--port', str(port)]
    server = subprocess.Popen([sys.executable, '-m', *command], cwd=ROOT, env=environment)
    try:
        wait_for_server(server, url)
        yield url, time.perf_counter() - started
    finally:
        if server.poll() is None:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()


def measure(page, url, photos, *, expected_frontage, expected_validation=None):
    page.goto(url)
    page.locator('[data-demo="reponedor"]').click()
    page.locator('#login-form button[type="submit"]').click()
    page.locator('[data-route="analysis"]').click()
    preparation_before = page.request.get(url + '/api/health').json().get('model_preparation', {})
    rows = []
    first_finished = None
    for photo in photos:
        started = time.perf_counter()
        page.locator('#analysis-file').set_input_files(str(photo))
        with page.expect_response(lambda response: response.url == url + '/api/analyze'
                                   and response.request.method == 'POST', timeout=60_000) as pending:
            page.locator('#analyze-button').click()
        response = pending.value
        if not response.ok:
            raise RuntimeError(f'{photo.name}: HTTP {response.status} {response.text()}')
        if expected_validation and response.headers.get("x-gondola-validation") != expected_validation:
            raise RuntimeError(f'{photo.name}: el servidor no marcó la configuración experimental')
        payload = response.json()
        if payload.get('frontage_mode') != expected_frontage:
            raise RuntimeError(f'{photo.name}: el servidor no ejecutó el análisis solicitado')
        page.wait_for_function(
            """() => {
                const result = document.querySelector('#analysis-result .result-image');
                return result && result.complete && result.naturalWidth > 0 &&
                    !document.querySelector('#analyze-button').disabled;
            }""", timeout=60_000)
        # Esperar a que el navegador presente la foto decodificada.
        page.evaluate('() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))')
        finished = time.perf_counter()
        if first_finished is None:
            first_finished = finished
        seconds = finished - started
        if payload['low_stock_alert'] is not None or payload['threshold_applied'] is not False:
            raise RuntimeError(f'{photo.name}: la demo activó una alerta operativa')
        shown = page.locator('#analysis-result').inner_text()
        candidate_shown = 'Posible bajo stock' in shown
        if candidate_shown != payload['low_stock_candidate'] or 'Avisos automáticos desactivados.' not in shown:
            raise RuntimeError(f'{photo.name}: la pantalla no coincide con la decisión devuelta por la API')
        stable_result = {field: payload[field] for field in (
            'image_size', 'occupancy_percent', 'shelves', 'structural_shelves',
            'product_detections', 'replenishment_preview',
        )}
        result_signature = hashlib.sha256(json.dumps(stable_result, sort_keys=True).encode('utf8')).hexdigest()
        rows.append({'image': photo.name, 'sha256': hashlib.sha256(photo.read_bytes()).hexdigest(),
                     'result_sha256': result_signature, 'seconds': seconds,
                     'candidate_visible': candidate_shown, 'operational_alert': None})
        print(f'{len(rows)}/{len(photos)} {photo.name}: {seconds:.3f} s', flush=True)
    preparation_after = page.request.get(url + '/api/health').json().get('model_preparation', {})
    return rows, first_finished, preparation_before, preparation_after


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('images', nargs='+', type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--edge-path', type=Path, default=DEFAULT_EDGE)
    parser.add_argument('--port', type=int, default=8766)
    parser.add_argument('--cpu', default=os.environ.get('PROCESSOR_IDENTIFIER', platform.processor()))
    candidates = parser.add_mutually_exclusive_group()
    candidates.add_argument('--candidato-perspectiva', action='store_true',
                            help='Inicia un servidor aislado con el candidato de frente oblicuo')
    candidates.add_argument('--candidato-modulo-rapido', action='store_true',
                            help='Mide el candidato local con confirmación del módulo y líneas compartidas')
    parser.add_argument('--preparar-modelos', action='store_true',
                        help='Carga los modelos en segundo plano desde el arranque')
    args = parser.parse_args()
    photos = [path.resolve() for path in args.images]
    if len(photos) < 3 or any(not photo.is_file() for photo in photos):
        parser.error('Se requieren al menos tres archivos de imagen existentes')
    if not args.edge_path.is_file():
        parser.error('Indica la ubicación de Microsoft Edge con --edge-path')
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        parser.error('Instala Playwright en el entorno de pruebas con python -m pip install playwright')

    expected_frontage = 'perspective_validation' if args.candidato_perspectiva or args.candidato_modulo_rapido else 'standard'
    candidate_config = 'module-shared-lines' if args.candidato_modulo_rapido else None
    launched = time.perf_counter()
    with local_server(args.port, perspective_candidate=args.candidato_perspectiva,
                      module_candidate=args.candidato_modulo_rapido,
                      prepare_models=args.preparar_modelos) as (url, startup_seconds):
        with sync_playwright() as driver:
            browser = driver.chromium.launch(executable_path=str(args.edge_path), headless=True)
            browser_runtime = browser.version
            try:
                rows, first_finished, preparation_before, preparation_after = measure(
                    browser.new_page(), url, photos, expected_frontage=expected_frontage,
                    expected_validation=candidate_config)
            finally:
                browser.close()
    warm = [row['seconds'] for row in rows[1:]]
    result = {'scope': 'Adjuntar foto local, analizar, recibir respuesta y mostrar la imagen decodificada',
              'browser': f'Microsoft Edge {browser_runtime} sin interfaz', 'cpu': args.cpu,
              'frontage_mode': expected_frontage,
              'validation_candidate': candidate_config,
              'model_preparation_requested': args.preparar_modelos,
              'preparation_before_first_photo': preparation_before, 'preparation_at_end': preparation_after,
              'operating_system': platform.platform(), 'torch_threads_environment': 6,
              'startup_to_health_seconds': startup_seconds, 'first_analysis_seconds': rows[0]['seconds'],
              'server_launch_to_first_result_seconds': first_finished - launched,
              'warm_p50_seconds': median(warm), 'warm_p95_seconds': quantiles(warm, n=100, method='inclusive')[94],
              'target_seconds': 5, 'warm_requests_over_target': sum(seconds > 5 for seconds in warm),
              'rows': rows}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    print(f'p95 en caliente: {result["warm_p95_seconds"]:.3f} s')


if __name__ == '__main__':
    main()
