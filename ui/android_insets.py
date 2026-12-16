"""Fit the SDL surface inside Android's system bars."""

from android.runnable import run_on_ui_thread
from jnius import PythonJavaClass, autoclass, java_method
from kivy.clock import Clock


class _SystemBarInsets(PythonJavaClass):
    __javainterfaces__ = ["android/view/View$OnApplyWindowInsetsListener"]

    @java_method("(Landroid/view/View;Landroid/view/WindowInsets;)Landroid/view/WindowInsets;")
    def onApplyWindowInsets(self, view, window_insets):
        types = autoclass("android.view.WindowInsets$Type")
        inset = window_insets.getInsets(types.systemBars() | types.displayCutout())
        view.setPadding(inset.left, inset.top, inset.right, inset.bottom)
        return window_insets


_listener = None
_back_callback = None


class _SystemBack(PythonJavaClass):
    __javainterfaces__ = ["android/window/OnBackInvokedCallback"]

    def __init__(self, navigate_back):
        super().__init__()
        self._navigate_back = navigate_back

    @java_method("()V")
    def onBackInvoked(self):
        Clock.schedule_once(self._navigate, 0)

    def _navigate(self, _dt):
        self._navigate_back()


@run_on_ui_thread
def configure_android_window(navigate_back):
    global _listener, _back_callback
    sdk = autoclass("android.os.Build$VERSION").SDK_INT
    activity = autoclass("org.kivy.android.PythonActivity").mActivity
    if sdk >= 33:
        _back_callback = _SystemBack(navigate_back)
        dispatcher = activity.getOnBackInvokedDispatcher()
        priority = autoclass("android.window.OnBackInvokedDispatcher").PRIORITY_DEFAULT
        dispatcher.registerOnBackInvokedCallback(priority, _back_callback)
    if sdk >= 35:
        content = activity.findViewById(autoclass("android.R$id").content)
        content.setBackgroundColor(autoclass("android.graphics.Color").rgb(26, 28, 36))
        flags = autoclass("android.view.WindowInsetsController")
        controller = activity.getWindow().getInsetsController()
        if controller is not None:
            controller.setSystemBarsAppearance(
                0, flags.APPEARANCE_LIGHT_STATUS_BARS | flags.APPEARANCE_LIGHT_NAVIGATION_BARS
            )
        _listener = _SystemBarInsets()
        content.setOnApplyWindowInsetsListener(_listener)
        content.requestApplyInsets()
