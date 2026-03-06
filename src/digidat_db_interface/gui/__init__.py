"""
GUI frontend for DIGIdat.
Provides a PyQt-based interface for exploring DIGIdat measurements.
"""

from .digidat_gui import MeasurementLoader, main

__all__ = ["MeasurementLoader", "main"]
