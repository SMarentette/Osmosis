"""WeatherFile wrapper for OpenStudio weather file objects."""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import openstudio

from .base import OsmObject
from .registry import register_custom_wrapper

if TYPE_CHECKING:
    from .model import Model


@register_custom_wrapper("WeatherFile")
class WeatherFile(OsmObject):
    """Pythonic wrapper around OS:WeatherFile."""

    @property
    def path(self) -> Path | None:
        """Return the EPW file path stored on this weather file, or None."""
        opt = self._os_obj.path()
        if not opt.is_initialized():
            return None
        return Path(openstudio.toString(opt.get()))

    @property
    def epw_path(self) -> Path | None:
        """Alias for :attr:`path`."""
        return self.path

    @classmethod
    def set_from_epw(cls, model: "Model", epw_path: str | Path) -> "WeatherFile":
        """Set the model's weather file from an EPW file path.

        Args:
            model: The Osmosis Model to update.
            epw_path: Path to the .epw file.

        Returns:
            The WeatherFile wrapper for the newly-set weather file.

        Raises:
            ValueError: If the EPW cannot be parsed or set.
        """
        epw_path = Path(epw_path)
        optional_epw = openstudio.EpwFile.load(openstudio.toPath(str(epw_path)))
        if not optional_epw.is_initialized():
            raise ValueError(f"Could not parse EPW file '{epw_path}'.")

        optional_weather = openstudio.model.WeatherFile.setWeatherFile(
            model.raw, optional_epw.get()
        )
        if not optional_weather.is_initialized():
            raise ValueError(f"Could not set model weather file to '{epw_path}'.")

        return cls(optional_weather.get())

    def resolve(self, search_dirs: list[Path | str] | None = None) -> Path | None:
        """Resolve the EPW path to an existing file.

        Checks whether the stored path exists. If it is relative, searches
        the current working directory and any additional *search_dirs*.

        Returns:
            The resolved absolute path if found, otherwise None.
        """
        weather_path = self.path
        if weather_path is None:
            return None

        if weather_path.is_absolute():
            return weather_path if weather_path.exists() else None

        candidates = [Path.cwd() / weather_path]
        for d in search_dirs or []:
            d = Path(d)
            candidates.append(d / weather_path)
            candidates.append(d / "weather" / weather_path.name)

        for candidate in candidates:
            if candidate.exists():
                return candidate

        return None

    def remove(self):
        """Remove the weather file reference from the model."""
        self._os_obj.remove()
