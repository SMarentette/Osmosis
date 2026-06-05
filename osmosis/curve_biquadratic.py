"""Wrapper for openstudio.model.CurveBiquadratic"""
from .base import OsmObject
from .registry import register_custom_wrapper


@register_custom_wrapper('CurveBiquadratic')
class CurveBiquadratic(OsmObject):
    """Wrapper for the biquadratic curve: f(x,y) = C1 + C2*x + C3*x^2 + C4*y + C5*y^2 + C6*x*y

    Most properties are handled by OsmObject's auto-mapping. This class
    provides explicit properties only for the SDK names that do not survive
    the snake_case → camelCase transform intact:

      coefficient_3x_pow_2   (SDK: coefficient3xPOW2   – "POW" is all-caps)
      coefficient_5y_pow_2   (SDK: coefficient5yPOW2   – "POW" is all-caps)
      coefficient_6x_times_y (SDK: coefficient6xTIMESY – "TIMES" is all-caps)
      minimum_value_of_x     (SDK: minimumValueofx     – trailing "x" is lowercase)
      maximum_value_of_x     (SDK: maximumValueofx     – trailing "x" is lowercase)
      minimum_value_of_y     (SDK: minimumValueofy     – trailing "y" is lowercase)
      maximum_value_of_y     (SDK: maximumValueofy     – trailing "y" is lowercase)

    ``_kwarg_aliases`` maps the same snake_case names to their exact SDK setter
    so that ComponentManager.create(**kwargs) also resolves them correctly.
    """

    _kwarg_aliases: dict[str, str] = {
        'coefficient_3x_pow_2':   'setCoefficient3xPOW2',
        'coefficient_5y_pow_2':   'setCoefficient5yPOW2',
        'coefficient_6x_times_y': 'setCoefficient6xTIMESY',
        'minimum_value_of_x':     'setMinimumValueofx',
        'maximum_value_of_x':     'setMaximumValueofx',
        'minimum_value_of_y':     'setMinimumValueofy',
        'maximum_value_of_y':     'setMaximumValueofy',
    }

    # --- C3 ---

    @property
    def coefficient_3x_pow_2(self) -> float:
        return self._os_obj.coefficient3xPOW2()

    @coefficient_3x_pow_2.setter
    def coefficient_3x_pow_2(self, value: float) -> None:
        self._os_obj.setCoefficient3xPOW2(value)

    # --- C5 ---

    @property
    def coefficient_5y_pow_2(self) -> float:
        return self._os_obj.coefficient5yPOW2()

    @coefficient_5y_pow_2.setter
    def coefficient_5y_pow_2(self, value: float) -> None:
        self._os_obj.setCoefficient5yPOW2(value)

    # --- C6 ---

    @property
    def coefficient_6x_times_y(self) -> float:
        return self._os_obj.coefficient6xTIMESY()

    @coefficient_6x_times_y.setter
    def coefficient_6x_times_y(self, value: float) -> None:
        self._os_obj.setCoefficient6xTIMESY(value)

    # --- x bounds ---

    @property
    def minimum_value_of_x(self) -> float:
        return self._os_obj.minimumValueofx()

    @minimum_value_of_x.setter
    def minimum_value_of_x(self, value: float) -> None:
        self._os_obj.setMinimumValueofx(value)

    @property
    def maximum_value_of_x(self) -> float:
        return self._os_obj.maximumValueofx()

    @maximum_value_of_x.setter
    def maximum_value_of_x(self, value: float) -> None:
        self._os_obj.setMaximumValueofx(value)

    # --- y bounds ---

    @property
    def minimum_value_of_y(self) -> float:
        return self._os_obj.minimumValueofy()

    @minimum_value_of_y.setter
    def minimum_value_of_y(self, value: float) -> None:
        self._os_obj.setMinimumValueofy(value)

    @property
    def maximum_value_of_y(self) -> float:
        return self._os_obj.maximumValueofy()

    @maximum_value_of_y.setter
    def maximum_value_of_y(self, value: float) -> None:
        self._os_obj.setMaximumValueofy(value)
