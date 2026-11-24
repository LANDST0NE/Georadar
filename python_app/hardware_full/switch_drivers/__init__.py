"""Switch driver implementations for native GPIO and mock operation."""

from python_app.hardware_full.switch_drivers.h7992_driver import H7992Driver
from python_app.hardware_full.switch_drivers.hmc349a_driver import HMC349ADriver
from python_app.hardware_full.switch_drivers.interface import SwitchDriverProtocol
from python_app.hardware_full.switch_drivers.mock_driver import MockSwitchDriver

__all__ = [
    "H7992Driver",
    "HMC349ADriver",
    "MockSwitchDriver",
    "SwitchDriverProtocol",
]
