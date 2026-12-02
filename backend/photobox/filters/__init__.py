"""Photo filters: costumes painted on the people in the live view and in the photo.

detect.py   finds faces and bodies (two neural networks, offline on the Pi)
library.py  loads the filters from frontend/filters/
place.py    computes where each picture goes (for live view and photo)
paint.py    paints them into the finished photo
live.py     follows people in the preview; the touch UI draws the costumes
"""

from .detect import Detector
from .library import Filter, load_filters
from .live import LiveFilter
from .paint import paint_file

__all__ = ["Detector", "Filter", "LiveFilter", "load_filters", "paint_file"]
