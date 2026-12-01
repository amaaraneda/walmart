"""Separate server configuration for the validation candidate."""

from .app import create_app
from .shelf_perspective import find_perspective_bands


app = create_app(experimental_frontage=find_perspective_bands)
