"""Home screen and its two-column navigation grid."""

from kivy.metrics import dp, sp
from kivy.uix.anchorlayout import AnchorLayout
from kivy.uix.behaviors import ButtonBehavior
from kivy.uix.gridlayout import GridLayout
from kivy.uix.scrollview import ScrollView
from kivymd.app import MDApp
from kivymd.uix.boxlayout import MDBoxLayout
from kivymd.uix.button import MDIconButton
from kivymd.uix.label import MDIcon, MDLabel
from kivymd.uix.screen import MDScreen

from ui.i18n import tr
from ui.widgets.card_container import CardBox


def _wrapped_label(text, style, color, minimum_height=0):
    label = MDLabel(
        text=text,
        font_style=style,
        halign="center",
        valign="middle",
        size_hint_y=None,
        theme_text_color="Custom",
        text_color=color,
    )

    def fit_width(widget, width):
        widget.text_size = (width, None)

    def fit_height(widget, texture_size):
        widget.height = max(dp(minimum_height), texture_size[1])

    label.bind(width=fit_width, texture_size=fit_height)
    fit_height(label, label.texture_size)
    return label


class MenuCard(ButtonBehavior, CardBox):
    """Navigation tile that grows with its translated text."""

    def __init__(self, title, icon, description, screen_name, screen_manager, **kwargs):
        super().__init__(**kwargs)
        self.screen_name = screen_name
        self.screen_manager = screen_manager
        self.orientation = "vertical"
        self.padding = [dp(10), dp(12)]
        self.spacing = dp(8)
        self.bg_color = (0.12, 0.15, 0.20, 1)
        self.radius = [dp(16)]

        icon_slot = AnchorLayout(size_hint_y=None, height=dp(34))
        icon_slot.add_widget(MDIcon(
            icon=icon,
            halign="center",
            font_size=sp(26),
            theme_text_color="Custom",
            text_color=(0.40, 0.75, 1, 1),
        ))
        self.add_widget(icon_slot)
        self.add_widget(_wrapped_label(title, "Subtitle2", (0.96, 0.97, 1, 1), minimum_height=34))
        self.add_widget(_wrapped_label(description, "Caption", (0.71, 0.76, 0.83, 1), minimum_height=32))

    def on_release(self):
        self.screen_manager.current = self.screen_name

    def on_state(self, _widget, state):
        self.bg_color = (0.17, 0.23, 0.32, 1) if state == "down" else (0.12, 0.15, 0.20, 1)


class HomeScreen(MDScreen):
    """Main menu screen with navigation cards."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.name = "home"

    def on_enter(self):
        if not self.children:
            self._build_ui()

    def _open_nav(self):
        MDApp.get_running_app().nav_drawer.set_state("toggle")

    def _build_ui(self):
        root = MDBoxLayout(orientation="vertical", md_bg_color=(0.07, 0.09, 0.12, 1))
        toolbar = MDBoxLayout(size_hint_y=None, height=dp(48), padding=[dp(8), 0])
        toolbar.add_widget(MDIconButton(
            icon="menu",
            on_release=lambda *_: self._open_nav(),
            theme_icon_color="Custom",
            icon_color=(0.96, 0.97, 1, 1),
        ))
        root.add_widget(toolbar)

        scroll = ScrollView(do_scroll_x=False, always_overscroll=False)
        content = MDBoxLayout(
            orientation="vertical", adaptive_height=True, spacing=dp(14),
            padding=[dp(16), 0, dp(16), dp(20)],
        )
        header = MDBoxLayout(orientation="vertical", adaptive_height=True, spacing=dp(6))
        header.add_widget(_wrapped_label("E-Stim 2B", "H5", (0.96, 0.97, 1, 1)))
        header.add_widget(_wrapped_label(
            tr("Erstelle & spiele individuelle Stimulationsmuster"), "Body2", (0.71, 0.76, 0.83, 1),
        ))
        content.add_widget(header)

        grid = GridLayout(cols=2, spacing=dp(10), size_hint_y=None, row_force_default=True)
        grid.bind(minimum_height=grid.setter("height"))
        menu_items = [
            ("Generator", "sine-wave", "Wellenformen\nmanuell erstellen", "generator"),
            ("Session Builder", "playlist-music", "Sessions aus\nSegmenten bauen", "session_builder"),
            ("Auto-Generator", "auto-fix", "Sessions\nautomatisch erzeugen", "auto_generator"),
            ("Player", "play-circle", "Sessions abspielen\n& live anpassen", "player"),
            ("Bibliothek", "folder-music", "Gespeicherte\nSessions verwalten", "library"),
            ("Einstellungen", "cog", "Audio & App\nkonfigurieren", "settings"),
        ]
        def size_rows(*_):
            grid.row_default_height = max(card.minimum_height for card in grid.children)

        for title, icon, description, screen in menu_items:
            card = MenuCard(tr(title), icon, tr(description).replace("\n", " "), screen, self.manager)
            grid.add_widget(card)
            card.bind(minimum_height=size_rows)
        size_rows()

        content.add_widget(grid)
        scroll.add_widget(content)

        def update_scroll(*_):
            scroll.do_scroll_y = content.height > scroll.height

        content.bind(height=update_scroll)
        scroll.bind(height=update_scroll)
        root.add_widget(scroll)
        self.add_widget(root)
