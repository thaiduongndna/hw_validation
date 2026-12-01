from ..core.dependencies import *

class ProtocolTabSwitcher(ttk.Frame):
    """Protocol-page container navigated by one compact dropdown list."""

    # Tk/ttk does not provide reliable per-widget alpha on Windows.  These
    # layered near-white surfaces give the same light glass/card impression
    # without the artefacts caused by true transparent child windows.
    # Native Tk child widgets cannot be transparent independently on Windows.
    # A translucent-looking interface is therefore composed from layered,
    # low-contrast surfaces.  This avoids the text/raster artefacts caused by
    # setting a true alpha value on the whole application window.
    BAR_BACKGROUND = "#F8FAFC"
    TAB_IDLE = "#EEF2FF"
    TAB_IDLE_TEXT = "#475569"
    TAB_ACTIVE = "#4F46E5"

    def __init__(self, parent: tk.Misc) -> None:
        super().__init__(parent, style="App.TFrame")
        self.bar = ttk.Frame(self, padding=(14, 10), style="ProtocolBar.TFrame")
        self.bar.grid(row=0, column=0, sticky="ew")
        ttk.Label(self.bar, text="SELECT PROTOCOL", style="ProtocolSelect.TLabel").pack(side="left", padx=(2, 12))
        self._selector = tk.StringVar()
        # A Menu-based control gives a reliable full-row hover effect on
        # Windows, unlike the native ttk Combobox Listbox which ignores style
        # settings on some themes.  It also never selects the field text.
        self._picker = ttk.Menubutton(self.bar, textvariable=self._selector, width=28,
                                      style="Protocol.TMenubutton", cursor="hand2", direction="below")
        self._picker.pack(side="left")
        self._picker.bind("<Enter>", lambda _event: self._picker.state(["active"]), add="+")
        self._picker.bind("<Leave>", lambda _event: self._picker.state(["!active"]), add="+")
        self._menu = tk.Menu(self._picker, tearoff=False, background="#F8FAFC", foreground="#1E293B",
                             activebackground="#E0E7FF", activeforeground="#312E81", borderwidth=0,
                             relief="flat", activeborderwidth=0, font=("Segoe UI", 12))
        self._menu.configure(postcommand=self._sync_protocol_menu_width)
        self._picker.configure(menu=self._menu)
        self.pages = ttk.Frame(self, style="App.TFrame")
        self.pages.grid(row=1, column=0, sticky="nsew")
        self.columnconfigure(0, weight=1); self.rowconfigure(1, weight=1)
        self._tabs: list[tuple[ttk.Frame, str]] = []
        self._selected = 0
        self.on_select: Callable[[str], None] | None = None

    def add(self, page: ttk.Frame, text: str) -> None:
        self._tabs.append((page, text))
        page.grid(row=0, column=0, sticky="nsew")
        self.pages.columnconfigure(0, weight=1); self.pages.rowconfigure(0, weight=1)
        # ``grid`` raises newly-created siblings by default.  Always restore
        # the currently selected page so opening the application displays the
        # same content as the highlighted tab, rather than the last tab made.
        self._tabs[self._selected][0].tkraise()
        self._draw()

    def tabs(self) -> tuple[str, ...]:
        return tuple(str(page) for page, _ in self._tabs)

    def tab(self, index: int, option: str) -> str:
        if option != "text":
            raise ValueError("ProtocolTabSwitcher supports only the tab text option.")
        return self._tabs[index][1]

    def select(self, index: int) -> None:
        if not 0 <= index < len(self._tabs):
            return
        self._selected = index
        self._tabs[index][0].tkraise()
        self._draw()
        if self.on_select is not None:
            self.on_select(self._tabs[index][1])

    def current_text(self) -> str:
        return self._tabs[self._selected][1] if self._tabs else "I2C"

    @staticmethod
    def _rounded(canvas: tk.Canvas, x1: float, y1: float, x2: float, y2: float,
                 radius: float, **kwargs: object) -> int:
        points = (x1 + radius, y1, x2 - radius, y1, x2, y1, x2, y1 + radius,
                  x2, y2 - radius, x2, y2, x2 - radius, y2, x1 + radius, y2,
                  x1, y2, x1, y2 - radius, x1, y1 + radius, x1, y1)
        return canvas.create_polygon(points, smooth=True, splinesteps=18, **kwargs)

    def _geometry(self) -> list[tuple[float, float, float, float]]:
        # The protocol list grows over time.  Divide the available bar width
        # instead of retaining a fixed pixel width, so every tab remains
        # visible at application start (including on a 1100 px display).
        count = max(len(self._tabs), 1)
        width = max(self.bar.winfo_width(), 1)
        start, end = 10, max(11, width - 10)
        tab_width = max(1.0, (end - start) / count)
        return [(start + index * tab_width, 11,
                 start + (index + 1) * tab_width, 51)
                for index in range(len(self._tabs))]

    def _sync_protocol_menu_width(self) -> None:
        """Match the posted menu's pixel width to the protocol control."""
        try:
            target = self._picker.winfo_width()
            if target <= 1:
                target = self._picker.winfo_reqwidth()
            font = tkfont.Font(font=self._menu.cget("font"))
            space_width = max(font.measure(" "), 1)
            # A Tk Menu obtains its width from its longest label.  Windows
            # adds a 54 px gutter/border around the command text; account for
            # it so its outside edge aligns with the Menubutton's edge.
            for index, text in enumerate(getattr(self, "_menu_labels", ())):
                spaces = max(0, round((target - 54 - font.measure(text)) / space_width))
                self._menu.entryconfigure(index, label=text + " " * spaces)
        except tk.TclError:
            pass

    def _draw(self) -> None:
        labels = [text for _page, text in self._tabs]
        self._menu_labels = labels
        self._menu.delete(0, "end")
        for index, text in enumerate(labels):
            self._menu.add_command(label=text, command=lambda value=index: self.select(value))
        if labels:
            self._selector.set(labels[self._selected])
        self.after_idle(self._sync_protocol_menu_width)

    def _tab_at(self, event: tk.Event) -> int | None:
        for index, (x1, y1, x2, y2) in enumerate(self._geometry()):
            if x1 <= event.x <= x2 and y1 <= event.y <= y2:
                return index
        return None

    def _click(self, event: tk.Event) -> None:
        hit = self._tab_at(event)
        if hit is not None:
            self.select(hit)

    def _hover(self, event: tk.Event) -> None:
        hit = self._tab_at(event)
        if hit != self._hovered:
            self._hovered = hit
            self._draw()
