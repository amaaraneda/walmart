"""Prueba el traspaso local de un aviso de prueba al perfil de reponedor."""

import argparse
import importlib
import json
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image

from backend.coverage import Box
from backend.shelf_rails import Rail, RailBand
from scripts.medir_demo_navegador import DEFAULT_EDGE, local_server


class FixtureDetector:
    ready = True
    metadata = {}

    def __init__(self, boxes):
        self.boxes = boxes

    def predict(self, _image):
        return self.boxes


def controlled_results():
    """Execute the real endpoint with controlled detections and shelf geometry."""
    api = importlib.import_module('backend.app')
    buffer = BytesIO()
    Image.new('RGB', (100, 100), '#88949c').save(buffer, format='PNG')
    band = RailBand(Rail(10, 90, 30, 0), Rail(10, 90, 70, 0), 50)
    tests = [('25 %', 25, True), ('30 % exacto', 30, False), ('35 %', 35, False),
             ('Sin evidencia', None, False)]

    with (patch.object(api, 'companion_detector', FixtureDetector([])),
          patch.object(api, 'find_rail_bands', return_value=[band]),
          TestClient(api.app) as client):
        results = []
        for label, occupancy, expected in tests:
            half_gap = .4 * (100 - occupancy) if occupancy is not None else 0
            gaps = [Box(50 - half_gap, 35, 50 + half_gap, 65, .9)] if half_gap else []
            with patch.object(api, 'void_candidate_detector', FixtureDetector(gaps)):
                response = client.post('/api/analyze', files={'image': ('control.png', buffer.getvalue(), 'image/png')})
            response.raise_for_status()
            payload = response.json()
            assert payload['low_stock_alert'] is None
            assert payload['threshold_applied'] is False
            assert bool(payload['replenishment_preview']) == expected
            results.append((label, expected, payload))
    return results


def analyze(page, url, photo):
    page.locator('#analysis-file').set_input_files(str(photo))
    with page.expect_response(lambda response: response.url == url + '/api/analyze'
                               and response.request.method == 'POST', timeout=60_000) as pending:
        page.locator('#analyze-button').click()
    response = pending.value
    assert response.ok
    page.wait_for_function("() => !document.querySelector('#analyze-button').disabled")
    return response.json()


def login(page, profile):
    page.locator(f'[data-demo="{profile}"]').click()
    page.locator('#login-form button[type="submit"]').click()


def verify(browser, url, photo, controls, screenshot, *, expect):
    page = browser.new_page(viewport={'width': 1200, 'height': 880})
    external_requests = []

    def track(request):
        if request.url.startswith(('http://', 'https://')) and not request.url.startswith(url + '/'):
            external_requests.append(request.url)

    page.on('request', track)
    page.goto(url)
    login(page, 'supervisor')
    expect(page.locator('#trial-inbox')).to_be_hidden()
    page.locator('[data-route="analysis"]').click()
    valid = analyze(page, url, photo)
    assert valid['replenishment_preview']['mode'] == 'simulation'
    assert valid['low_stock_alert'] is None
    preparation = page.locator('#prepare-test-notice')
    expect(preparation).to_be_visible()
    preparation.click()
    expect(preparation).to_be_disabled()
    preparation.dispatch_event('click')
    expect(page.locator('#prepare-test-status')).to_contain_text('perfil Reponedor')

    # Validate the same presentation on the application's real frontend with
    # deterministic responses from the endpoint exercised under known geometry.
    controlled_ui = []
    for label, expected, payload in controls:
        def intercept(route):
            route.fulfill(json=payload)

        page.route('**/api/analyze', intercept)
        try:
            analyze(page, url, photo)
            if expected:
                expect(preparation).to_be_visible()
            else:
                expect(preparation).to_have_count(0)
            controlled_ui.append({'case': label, 'preview_available': expected, 'operational_alert': None})
        finally:
            page.unroute('**/api/analyze', intercept)

    page.locator('#logout-button').click()
    login(page, 'reponedor')
    page.locator('[data-route="dashboard"]').click()
    inbox = page.locator('#trial-inbox')
    expect(inbox).to_be_visible()
    expect(inbox.get_by_role('listitem')).to_have_count(1)
    expect(inbox.get_by_role('listitem')).to_contain_text(photo.name)
    expect(inbox.get_by_role('listitem')).to_contain_text('hasta')
    expect(page.locator('#trial-inbox-status')).to_contain_text('1 aviso pendiente')

    screenshot_bytes = page.screenshot(type='jpeg', full_page=True) if screenshot else None
    page.set_viewport_size({'width': 390, 'height': 820})
    expect(inbox.get_by_role('button', name='Marcar revisado')).to_be_visible()
    assert page.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth")
    inbox.get_by_role('button', name='Marcar revisado').click()
    expect(page.locator('#trial-inbox-status')).to_have_text('Sin avisos pendientes.')
    page.set_viewport_size({'width': 1200, 'height': 880})
    page.reload()
    expect(inbox.get_by_role('listitem')).to_contain_text('Revisado')
    inbox.get_by_role('button', name='Marcar revisado').wait_for(state='detached')
    page.locator('[data-route="analysis"]').click()
    assert analyze(page, url, photo)['replenishment_preview']['mode'] == 'simulation'
    expect(preparation).to_have_count(0)
    assert not external_requests, external_requests
    page.close()

    if screenshot:
        screenshot.parent.mkdir(parents=True, exist_ok=True)
        screenshot.write_bytes(screenshot_bytes)
    return {'photo': photo.name, 'prepared_by': 'Supervisor', 'reviewed_by': 'Reponedor',
            'candidate_levels': valid['replenishment_preview']['levels'], 'survives_same_tab_reload': True,
            'review_verified_on_mobile': True, 'operational_alert': None, 'external_page_requests': external_requests,
            'controlled_cases': controlled_ui}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('photo', type=Path, help='Foto que produce un candidato de bajo stock en la demo actual')
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--screenshot', type=Path)
    parser.add_argument('--edge-path', type=Path, default=DEFAULT_EDGE)
    parser.add_argument('--port', type=int, default=8766)
    parser.add_argument('--preparar-modelos', action='store_true')
    args = parser.parse_args()
    if not args.photo.is_file() or not args.edge_path.is_file():
        parser.error('Se requieren una foto existente y la ubicación de Microsoft Edge')
    try:
        from playwright.sync_api import expect, sync_playwright
    except ImportError:
        parser.error('Instala Playwright en el entorno de pruebas con python -m pip install playwright')

    controls = controlled_results()
    with local_server(args.port, prepare_models=args.preparar_modelos) as (url, _), sync_playwright() as driver:
        browser = driver.chromium.launch(executable_path=str(args.edge_path), headless=True)
        try:
            report = verify(browser, url, args.photo.resolve(), controls, args.screenshot, expect=expect)
        finally:
            browser.close()
    report['model_preparation_requested'] = args.preparar_modelos
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(f'Aviso de prueba verificado. Evidencia en {args.output}')


if __name__ == '__main__':
    main()
