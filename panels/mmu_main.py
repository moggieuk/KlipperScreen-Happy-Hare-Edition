# -*- coding: utf-8 -*-
# Happy Hare MMU Software
#
# Copyright (C) 2022-2026  moggieuk#6538 (discord)
#                          moggieuk@hotmail.com
#
# Implements MMU_TEST_CONFIG command
#
#
# (\_/)
# ( *,*)
# (")_(") Happy Hare Ready
#
# This file may be distributed under the terms of the GNU GPLv3 license.
# Happy Hare MMU Software
#
import logging
import math

import cairo
import gi

gi.require_version("Gtk", "3.0")

from gi.repository import Gdk, GLib, Gtk, Pango

from ks_includes.screen_panel import ScreenPanel
from panels.mmu_gauges import EncoderDialGauge, FlowGuardDialGauge
from panels.mmu_mixin import (
    DIRECTION_LOAD,
    DIRECTION_UNLOAD,
    FILAMENT_POS_END_BOWDEN,
    FILAMENT_POS_EXTRUDER_ENTRY,
    FILAMENT_POS_HOMED_ENTRY,
    FILAMENT_POS_HOMED_EXTRUDER,
    FILAMENT_POS_HOMED_GATE,
    FILAMENT_POS_HOMED_TS,
    FILAMENT_POS_IN_BOWDEN,
    FILAMENT_POS_IN_EXTRUDER,
    FILAMENT_POS_LOADED,
    FILAMENT_POS_START_BOWDEN,
    FILAMENT_POS_UNKNOWN,
    FILAMENT_POS_UNLOADED,
    GATE_AVAILABLE,
    GATE_AVAILABLE_FROM_BUFFER,
    GATE_EMPTY,
    GATE_UNKNOWN,
    NO_FILAMENT_COLOR,
    NOT_SET,
    SENSOR_COMPRESSION,
    SENSOR_ENCODER,
    SENSOR_ENTRY_PREFIX,
    SENSOR_EXIT_PREFIX,
    SENSOR_EXTRUDER_ENTRY,
    SENSOR_PROPORTIONAL,
    SENSOR_SHARED_EXIT,
    SENSOR_TENSION,
    SENSOR_TOOLHEAD,
    TOOL_GATE_BYPASS,
    TOOL_GATE_UNKNOWN,
    MmuMixin,
    MmuUtils,
)

# Happy Hare: keys that must be present in 'printer.mmu' before the panel can render.
# KlipperScreen takes a single printer.objects.query snapshot during init, which can
# land while Klipper is still in 'startup' and Happy Hare has yet to publish its gate
# arrays. Subsequent subscription updates only carry *changed* fields, so keys absent
# from that snapshot never arrive on their own. See Screen.refresh_mmu_stats().
MMU_STATUS_KEYS = (
    "gate",
    "gate_color",
    "gate_spool_id",
    "gate_status",
    "filament_pos",
    "ttg_map",
)


def mmu_status_ready(printer):
    """True once 'printer.mmu' holds the fields the MMU panel needs to draw itself."""
    mmu = printer.get_stat("mmu")
    return all(key in mmu for key in MMU_STATUS_KEYS)


class Panel(ScreenPanel, MmuMixin):
    def __init__(self, screen, title):
        super().__init__(screen, title)

        # Updated by mixin spoolman refresh
        self.spools = {}

        # We need to keep track of just a little bit of UI state
        self.ui_runout_mark = 0.0
        self.min_tool = TOOL_GATE_BYPASS
        self._last_sync_feedback_bias_rounded = -9.9

        self._select_gate_timer = None
        self._select_gate_delay_ms = 700

        self.ui_sel_tool = NOT_SET
        self.init_tool_value()

        self.config_update()  # Get preferences

        # btn_states: The "gaps" are what functionality the state takes away. Multiple states are combined
        self.btn_states = {
            "all": [
                "check_gates",
                "tool",
                "unload",
                "picker",
                "pause",
                "message",
                "extrude",
                "unlock",
                "resume",
                "manage",
                "more",
            ],
            "printing": ["pause", "more"],
            "pause_locked": [
                "check_gates",
                "tool",
                "unload",
                "picker",
                "message",
                "unlock",
                "resume",
                "manage",
                "more",
            ],
            "paused": [
                "check_gates",
                "tool",
                "unload",
                "picker",
                "message",
                "extrude",
                "resume",
                "manage",
                "more",
            ],
            "idle": [
                "check_gates",
                "tool",
                "unload",
                "picker",
                "pause",
                "message",
                "extrude",
                "manage",
                "more",
            ],
            "bypass_loaded": [
                "unload",
                "pause",
                "message",
                "extrude",
                "unlock",
                "resume",
                "manage",
                "more",
            ],
            "bypass_unloaded": [
                "check_gates",
                "tool",
                "picker",
                "pause",
                "message",
                "extrude",
                "unlock",
                "resume",
                "manage",
                "more",
            ],
            "bypass_unknown": [
                "check_gates",
                "tool",
                "unload",
                "picker",
                "pause",
                "message",
                "extrude",
                "unlock",
                "resume",
                "manage",
                "more",
            ],
            "tool_loaded": [
                "check_gates",
                "tool",
                "unload",
                "picker",
                "pause",
                "message",
                "extrude",
                "unlock",
                "resume",
                "manage",
                "more",
            ],
            "tool_unloaded": [
                "check_gates",
                "tool",
                "unload",
                "picker",
                "pause",
                "message",
                "extrude",
                "unlock",
                "resume",
                "manage",
                "more",
            ],
            "tool_unknown": [
                "check_gates",
                "tool",
                "unload",
                "picker",
                "pause",
                "message",
                "extrude",
                "unlock",
                "resume",
                "manage",
                "more",
            ],
            "no_message": [
                "check_gates",
                "tool",
                "unload",
                "picker",
                "pause",
                "extrude",
                "unlock",
                "resume",
                "manage",
                "more",
            ],
            "busy": ["manage", "more"],
            "disabled": [],
        }

        self.labels = lbl = {
            "check_gates": self._gtk.Button("mmu_checkgates", "Gates", "color1"),
            "manage": self._gtk.Button("mmu_manage", "Manage...", "color2"),
            "t_decrease": self._gtk.Button("decrease", None, scale=self.bts * 1.2),
            "tool": self._gtk.Button("mmu_extruder", "Load T0", "color2"),
            "t_increase": self._gtk.Button("increase", None, scale=self.bts * 1.2),
            "picker": self._gtk.Button("mmu_tool_picker", "Tools...", "color3"),
            "unload": self._gtk.Button("mmu_unload", "Unload", "color4"),  # Doubles as eject button
            "pause": self._gtk.Button("pause", "MMU Pause", "color1"),
            "message": self._gtk.Button("warning", "Last Error", "color1"),
            "unlock": self._gtk.Button("heat-up", "Unlock", "color2"),
            "resume": self._gtk.Button("resume", "Resume", "color3"),
            "extrude": self._gtk.Button("extrude", "Extrude...", "color4"),
            "more": self._gtk.Button("mmu_more", "More...", "color1"),
            "tool_icon": self._gtk.Image(
                "mmu_extruder", self._gtk.img_width * 0.7, self._gtk.img_height * 0.7
            ),
            "tool_icon_overlay": Gtk.Overlay(),
            "tool_label": Gtk.Label("T?"),
            "filament": Gtk.Label("Filament: Unknown"),
            "select_bypass_img": self._gtk.Image("mmu_select_bypass"),  # Alternative for tool
            "load_bypass_img": self._gtk.Image("mmu_load_bypass"),  # Alternative for picker
            "unload_bypass_img": self._gtk.Image(
                "mmu_unload_bypass"
            ),  # Alternative for unload/eject
            "eject_img": self._gtk.Image(
                "mmu_eject"
            ),  # Alternative for unload button to fully eject
            "sync_drive_img": self._gtk.Image(
                "mmu_synced_extruder", self._gtk.img_width * 0.7, self._gtk.img_height * 0.7
            ),  # Alternative for tool_icon
        }

        # Overlay for extruder temperature
        image_box = Gtk.Box()
        image_box.set_valign(Gtk.Align.START)
        image_box.set_margin_right(8)
        image_box.set_margin_bottom(12)
        image_box.add(lbl["tool_icon"])
        lbl["tool_icon_overlay"].add(image_box)

        lbl["tool_badge"] = tb = Gtk.Label(label="-°C")
        tb.set_halign(Gtk.Align.END)
        tb.set_valign(Gtk.Align.END)
        tb.set_margin_end(1)
        tb.set_margin_bottom(1)
        tb.get_style_context().add_class("mmu_tool_badge")
        lbl["tool_icon_overlay"].add_overlay(tb)

        lbl["unload_img"] = lbl["unload"].get_image()
        lbl["tool_img"] = lbl["tool"].get_image()
        lbl["tool_picker_img"] = lbl["picker"].get_image()
        lbl["tool_icon_pixbuf"] = lbl["tool_icon"].get_pixbuf()
        lbl["sync_drive_pixbuf"] = lbl["sync_drive_img"].get_pixbuf()

        lbl["check_gates"].connect("clicked", self.select_check_gates)
        lbl["manage"].connect(
            "clicked", self.menu_item_clicked, {"panel": "mmu_manage", "name": "MMU Manage"}
        )
        lbl["manage"].set_vexpand(False)
        lbl["t_decrease"].connect("clicked", self.select_tool, -1)
        lbl["tool"].connect("clicked", self.select_tool, 0)
        lbl["t_increase"].connect("clicked", self.select_tool, 1)
        lbl["picker"].connect("clicked", self.select_picker)
        lbl["unload"].connect("clicked", self.select_unload_eject)
        lbl["pause"].connect("clicked", self.select_pause)
        lbl["message"].connect("clicked", self.select_message)
        lbl["unlock"].connect("clicked", self.select_unlock)
        lbl["resume"].connect("clicked", self.select_resume)
        lbl["extrude"].connect(
            "clicked", self.menu_item_clicked, {"panel": "extrude", "name": "Extrude"}
        )
        lbl["more"].connect("clicked", self._screen._go_to_submenu, "mmu")

        lbl["t_increase"].set_hexpand(False)
        lbl["t_increase"].get_style_context().add_class("mmu_sel_increase")
        lbl["t_decrease"].set_hexpand(False)
        lbl["t_decrease"].get_style_context().add_class("mmu_sel_decrease")

        lbl["tool_label"].get_style_context().add_class("mmu_tool_text")
        lbl["tool_label"].set_xalign(0)
        lbl["filament"].set_xalign(0)

        # Notebook corner "layers" ---------------------------------

        notebook_corner = Gtk.Notebook()
        lbl["notebook_corner"] = notebook_corner
        notebook_corner.set_show_tabs(False)
        self._notebook_corner_page_available = []
        self._notebook_corner_pages = {}
        page = 0

        notebook_overlay = Gtk.Overlay()
        lbl["notebook_overlay"] = notebook_overlay
        notebook_overlay.add(notebook_corner)
        next_label = Gtk.Label(label=">>>")
        lbl["notebook_corner_next"] = next_label
        next_label.set_size_request(24, 24)
        next_label.set_halign(Gtk.Align.END)
        next_label.set_valign(Gtk.Align.END)
        next_label.set_margin_end(4)
        next_label.set_margin_bottom(8)
        next_label.set_opacity(0.65)
        notebook_overlay.add_overlay(next_label)
        notebook_overlay.set_overlay_pass_through(next_label, True)

        # Manage frame
        manage_grid = Gtk.Grid()
        manage_grid.set_vexpand(True)
        manage_grid.set_column_homogeneous(True)
        manage_grid.set_row_homogeneous(False)
        manage_grid.attach(lbl["manage"], 1, 0, 6, 1)
        manage_grid.attach(Gtk.Label(), 0, 1, 6, 1)
        lbl["manage_frame"] = manage_frame = Gtk.Frame()
        lbl["manage_title"] = manage_title = Gtk.Label(label="Unit0")
        manage_title.set_ellipsize(Pango.EllipsizeMode.END)
        manage_title.set_max_width_chars(14)
        manage_title.set_single_line_mode(True)
        manage_frame.set_label_widget(manage_title)
        manage_frame.set_label_align(0.6, 0)
        manage_frame.add(manage_grid)
        notebook_corner.insert_page(self._clickable_page(manage_frame), None, page)
        self._notebook_corner_pages["manage"] = page
        page += 1

        # In print Encoder gauge
        lbl["encoder_gauge"] = encoder_gauge = EncoderDialGauge()
        lbl["encoder_frame"] = encoder_frame = Gtk.Frame()
        encoder_frame.set_label("Encoder")
        encoder_frame.set_label_align(0.5, 0)
        encoder_frame.add(encoder_gauge)
        notebook_corner.insert_page(self._clickable_page(encoder_frame), None, page)
        self._notebook_corner_pages["encoder"] = page
        page += 1

        # In print sync-feedback flowguard gauge
        lbl["flowguard_gauge"] = flowguard_gauge = FlowGuardDialGauge()
        lbl["flowguard_frame"] = flowguard_frame = Gtk.Frame()
        flowguard_frame.set_label("FlowGuard")
        flowguard_frame.set_label_align(0.5, 0)
        flowguard_frame.add(flowguard_gauge)
        notebook_corner.insert_page(self._clickable_page(flowguard_frame), None, page)
        self._notebook_corner_pages["flowguard"] = page
        page += 1

        # Selected spool details
        lbl["spool_details"] = spool_details = MmuSpoolDetails(self._printer, self)
        lbl["spool_details_frame"] = spool_details_frame = Gtk.Frame()
        spool_details_frame.set_label("Spool Details")
        spool_details_frame.set_label_align(0.5, 0)
        spool_details_frame.add(spool_details)
        notebook_corner.insert_page(self._clickable_page(spool_details_frame), None, page)
        self._notebook_corner_pages["spool_details"] = page
        page += 1

        self._notebook_corner_page_available = [True] * page
        notebook_corner.set_current_page(0)
        next_label.set_markup(self._notebook_page_indicator(0, page))

        # Pause button "layers" ------------------------------------
        pause_layer = Gtk.Notebook()
        lbl["pause_layer"] = pause_layer
        pause_layer.set_show_tabs(False)
        pause_layer.insert_page(self.labels["pause"], None, 0)
        pause_layer.insert_page(self.labels["message"], None, 1)

        # Assemble "classic" view --------------------------------------

        if not self.show_spool_tray:
            # Top line status ------------------------------------------
            top_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            top_box.pack_start(lbl["tool_icon_overlay"], False, True, 0)
            top_box.pack_start(lbl["tool_label"], True, True, 0)
            top_box.pack_start(lbl["filament"], True, True, 0)

            # Main textual status area ---------------------------------

            status_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
            # TextView has problems in this use case so use 5 separate labels...
            for i in range(5):
                name = f"status{i + 1}"
                label = Gtk.Label()
                lbl[name] = label
                label.get_style_context().add_class("mmu_unicode_mono")
                label.set_xalign(0)
                if i < 4:
                    label.get_style_context().add_class("mmu_status")
                    status_box.pack_start(label, False, True, 0)
                else:
                    lbl["filament_pos"] = label  # Alias for status5
                    label.get_style_context().add_class("mmu_status_filament")

            # Assemble upper section of panel ---------------------------

            top_grid = Gtk.Grid()
            top_grid.set_vexpand(False)
            top_grid.set_column_homogeneous(True)

            top_grid.attach(top_box, 0, 0, 9, 1)
            top_grid.attach(lbl["notebook_overlay"], 9, 0, 3, 3)
            top_grid.attach(
                status_box, 0, 1, 10, 1
            )  # Should be 9, not 10 (but this prevents accidental screen expansion)
            top_grid.attach(lbl["filament_pos"], 0, 2, 12, 1)  # Allows filament line line to extend

            # Assemble the two primary button rows ------------
            tool_grid = Gtk.Grid()
            tool_grid.set_column_homogeneous(False)
            tool_grid.attach(lbl["t_decrease"], 0, 0, 1, 1)
            tool_grid.attach(lbl["tool"], 1, 0, 1, 1)
            tool_grid.attach(lbl["t_increase"], 2, 0, 1, 1)

            main_grid = Gtk.Grid()
            main_grid.set_vexpand(True)
            main_grid.set_column_homogeneous(True)
            main_grid.attach(tool_grid, 0, 0, 6, 1)
            main_grid.attach(lbl["picker"], 6, 0, 2, 1)
            main_grid.attach(lbl["unload"], 8, 0, 2, 1)
            main_grid.attach(lbl["check_gates"], 10, 0, 2, 1)
            main_grid.attach(lbl["pause_layer"], 0, 1, 3, 1)
            main_grid.attach(lbl["unlock"], 3, 1, 2, 1)
            main_grid.attach(lbl["resume"], 5, 1, 2, 1)
            main_grid.attach(lbl["extrude"], 7, 1, 2, 1)
            main_grid.attach(lbl["more"], 9, 1, 3, 1)

            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
            box.pack_start(top_grid, False, True, 0)
            box.add(main_grid)

            scroll = self._gtk.ScrolledWindow()
            scroll.add(box)
            self.content.add(scroll)

        # Assemble new "visual" view -----------------------------------

        else:
            # Popup action buttons --------
            lbl["menu_select"] = self._gtk.Button("mmu_select_gate", "Select", "color1")
            lbl["menu_check"] = self._gtk.Button("mmu_checkgates", "Check Gates", "color1")
            lbl["menu_preload"] = self._gtk.Button("mmu_reset", "Preload", "color2")
            lbl["menu_load"] = self._gtk.Button("mmu_load", "Load", "color2")
            lbl["menu_unload"] = self._gtk.Button("mmu_unload", "Unload", "color3")
            lbl["menu_eject"] = self._gtk.Button("mmu_eject", "Eject", "color3")

            # Spool visualization --------
            lbl["spool_tray"] = MmuSpoolTray(self._printer, self)
            spool_frame = lbl["spool_frame"] = Gtk.Frame()
            spool_frame.set_label("Filament: Unknown")
            spool_frame.set_label_align(0.5, 0)
            spool_frame.add(lbl["spool_tray"])

            lbl["filament_pos"] = label = Gtk.Label()
            label.get_style_context().add_class("mmu_unicode_mono")
            label.get_style_context().add_class("mmu_status_filament")
            label.set_xalign(0)

            fil_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            fil_row.pack_start(lbl["tool_label"], False, False, 0)
            lbl["filament_pos"].set_hexpand(True)
            lbl["filament_pos"].set_halign(Gtk.Align.FILL)
            lbl["filament_pos"].set_xalign(0.0)  # Left-justify the text
            fil_row.pack_start(lbl["filament_pos"], True, True, 0)
            lbl["tool_icon_overlay"].set_margin_end(2)  # Right padding
            fil_row.pack_end(lbl["tool_icon_overlay"], False, False, 0)

            main_grid = Gtk.Grid()
            main_grid.set_vexpand(True)
            main_grid.set_column_homogeneous(True)

            main_grid.attach(lbl["spool_frame"], 0, 0, 9, 5)
            main_grid.attach(lbl["notebook_overlay"], 9, 0, 3, 5)
            main_grid.attach(fil_row, 0, 5, 12, 1)
            main_grid.attach(lbl["pause_layer"], 0, 6, 3, 2)
            main_grid.attach(lbl["unlock"], 3, 6, 2, 2)
            main_grid.attach(lbl["resume"], 5, 6, 2, 2)
            main_grid.attach(lbl["extrude"], 7, 6, 2, 2)
            main_grid.attach(lbl["more"], 9, 6, 3, 2)

            # Precautionary - make area scrollable
            scroll = self._gtk.ScrolledWindow()
            scroll.add(main_grid)

            self.content.add(scroll)

    def activate(self):
        self.config_update()

        if mmu_status_ready(self._printer):
            self.update_status()
            self.update_filament_status()
            self._update_notebook_corner_pages()

        else:
            # Happy Hare: MMU status is incomplete (see MMU_STATUS_KEYS). Ask for a fresh
            # snapshot and leave the panel in its default state rather than crashing; the
            # query response arrives as a status update and redraws the panel.
            logging.info("MMU: status incomplete, requesting refresh before rendering panel")
            self._screen.refresh_mmu_stats()

        self.spoolman_start_polling(callback=self.process_spoolman_update, interval=60)

    def deactivate(self):
        self.spoolman_stop_polling()

    def post_attach(self):
        # Gtk Notebook will only change layer after show_all() hence this extra callback to fix state
        self.update_active_buttons()

        if mmu_status_ready(self._printer) and self.show_spool_tray:
            gate = self._printer.get_stat("mmu", "gate")
            if gate != TOOL_GATE_UNKNOWN:
                self.labels["spool_tray"].scroll_gate_into_view(gate, center=True)

    def config_update(self):
        self.markup_status = self._config.get_main_config().getboolean("mmu_color_gates", True)
        self.markup_filament = self._config.get_main_config().getboolean(
            "mmu_color_filament", False
        )
        self.bold_filament = self._config.get_main_config().getboolean("mmu_bold_filament", False)
        self.bold_filament = self._config.get_main_config().getboolean("mmu_bold_filament", False)
        self.show_spool_tray = self._config.get_main_config().getboolean("mmu_spool_tray", True)

    def _next_notebook_corner_page(self, widget=None, event=None):
        notebook = self.labels["notebook_corner"]
        page = notebook.get_current_page()
        n_pages = notebook.get_n_pages()

        for i in range(1, n_pages + 1):
            candidate = (page + i) % n_pages

            if self._is_clickable_page(notebook, candidate):
                notebook.set_current_page(candidate)
                self._update_notebook_corner_indicator()
                break

        return True

    def _notebook_page_indicator(self, page, n_pages):
        indicator = []
        for i in range(n_pages):
            if not self._notebook_corner_page_available[i]:
                indicator.append("<span foreground='#666666'>○</span>")
            else:
                indicator.append("●" if i == page else "○")
        return "".join(indicator)

    def _update_notebook_corner_indicator(self):
        notebook = self.labels["notebook_corner"]
        self.labels["notebook_corner_next"].set_markup(
            self._notebook_page_indicator(
                notebook.get_current_page(),
                notebook.get_n_pages(),
            )
        )

    def _update_notebook_corner_pages(self):
        notebook = self.labels["notebook_corner"]
        mmu = self._printer.get_stat("mmu")
        printing = mmu.get("print_state") in ("started", "printing")

        availability = {
            "manage": not printing,
            "encoder": self.has_encoder(),
            "flowguard": self.has_buffer(),
            "spool_details": True,
        }

        for name, page in self._notebook_corner_pages.items():
            available = availability[name]
            self._notebook_corner_page_available[page] = available
            notebook.get_nth_page(page).set_sensitive(available)

        current_page = notebook.get_current_page()
        if not self._notebook_corner_page_available[current_page]:
            self._next_notebook_corner_page()
        else:
            self._update_notebook_corner_indicator()

    def _is_clickable_page(self, notebook, page_num):
        child = notebook.get_nth_page(page_num)
        return isinstance(child, Gtk.EventBox) and self._notebook_corner_page_available[page_num]

    def _clickable_page(self, child):
        event_box = Gtk.EventBox()
        event_box.add(child)
        event_box.connect("button-press-event", self._next_notebook_corner_page)
        return event_box

    def process_update(self, action, data):
        if action == "notify_status_update" and data is not None:
            filament_status_updated = False

            try:
                # v3 encoder
                if (
                    self.has_encoder() and "mmu_encoder mmu_encoder" in data
                ):  # There is only one mmu_encoder on v3
                    ee_data = data["mmu_encoder mmu_encoder"]
                    self.update_encoder()

                # v4 contains everything required in 'printer.mmu'
                if "mmu" in data:
                    e_data = data["mmu"]

                    if "unit" in e_data:
                        self._update_notebook_corner_pages()

                    # v4 encoder
                    if self.has_encoder() and "encoder" in e_data:
                        self.update_encoder()

                    # v4 buffer
                    if not filament_status_updated and self.has_buffer():
                        if "sync_feedback_state" in e_data:
                            self.update_filament_status()
                            filament_status_updated = True
                        elif (
                            "sync_feedback_bias_modelled" in e_data
                            and self._should_update_proportional()
                        ):
                            self.update_filament_status()
                            filament_status_updated = True

                    # Flowguard
                    if self.has_buffer() and any(
                        key in e_data for key in ("sync_feedback_flow_rate", "flowguard")
                    ):
                        self.update_flowguard()

                    # Selected spool/filament details
                    if any(
                        key in e_data
                        for key in (
                            "gate",
                            "gate_color",
                            "gate_filament_name",
                            "gate_material",
                            "gate_speed_override",
                            "gate_spool_id",
                            "gate_temperature",
                            "endless_spool_groups",
                        )
                    ):
                        self.update_spool_details()

                    # Tool, gate or maps
                    if any(
                        key in e_data
                        for key in (
                            "tool",
                            "gate",
                            "ttg_map",
                            "gate_status",
                            "gate_color",
                            "espooler",
                        )
                    ):
                        self.update_status()

                        # The spool tray may need to be scrolled so new gate is visible
                        if self.show_spool_tray and "gate" in e_data:
                            self.labels["spool_tray"].scroll_gate_into_view(e_data["gate"])

                    if not filament_status_updated or any(
                        key in e_data
                        for key in (
                            "tool",
                            "filament_pos",
                            "filament_direction",
                            "sensors",
                            "filament_remaining_color",
                            "filament_remaining",
                            "filament_cut_fragment",
                        )
                    ):
                        self.update_filament_status()
                        filament_status_updated = True

                    if any(
                        key in e_data for key in ("tool", "next_tool", "sync_drive", "filament")
                    ):
                        self.update_tool()

                    if "enabled" in e_data:
                        self.update_enabled()

                    if any(key in e_data for key in ("action", "print_state", "filament")):
                        ee_data = self.get_encoder_data()
                        if ee_data:
                            self.update_movement(encoder_position=ee_data["encoder_pos"])
                        else:
                            self.update_movement()

                    if "print_state" in e_data:
                        self.update_active_buttons()

                current_extruder = self._printer.get_stat("toolhead", "extruder")
                if "configfile" not in data:
                    if current_extruder in data:
                        self.update_extruder_temp()

            except KeyError:
                # Almost certainly a version mismatch of Happy Hare on the printer
                msg = "You are probably trying to connect to an incompatible"
                msg += "\nversion of Happy Hare on your printer. Ensure Happy Hare"
                msg += "\nis up-to-date, re-run Happy-Hare/install.sh on the"
                msg += "\nprinter, then make sure you restart Klipper."
                msg += "\n\nI'll bet this will work out for you :-)"
                self._screen.show_popup_message(msg, 3, save=True)
                logging.exception("MMU: KeyError")

    def process_spoolman_update(self):
        self.update_status()

    def init_tool_value(self):
        mmu = self._printer.get_stat("mmu")
        if self.ui_sel_tool == NOT_SET and mmu["tool"] != TOOL_GATE_UNKNOWN:
            self.ui_sel_tool = mmu["tool"]
        else:
            self.ui_sel_tool = 0

    def _mm_format(self, w, v):
        return f"{-v:.1f}mm"

    # Prevent unecessary updates
    def _should_update_proportional(self):
        mmu = self._printer.get_stat("mmu")
        value = mmu.get("sync_feedback_bias_modelled")
        return round(value, 1) != self._last_sync_feedback_bias_rounded

    def select_check_gates(self, widget):
        self._screen._confirm_send_action(
            None,
            "Check filament availabily in all MMU gates?\n\nAre you sure you want to continue?",
            "printer.gcode.script",
            {"script": "MMU_CHECK_GATE ALL=1 QUIET=1"},
        )

    def _schedule_gate_select(self):
        if self._select_gate_timer is not None:
            GLib.source_remove(self._select_gate_timer)

        self._select_gate_timer = GLib.timeout_add(
            self._select_gate_delay_ms,
            self.select_pending_gate,
        )

    def select_pending_gate(self):
        self._select_gate_timer = None

        mmu = self._printer.get_stat("mmu")
        if mmu["filament"] == "Unloaded":
            if self.ui_sel_tool == TOOL_GATE_BYPASS:
                self._screen._ws.api.gcode_script("MMU_SELECT_BYPASS")
            elif self.ui_sel_tool >= 0:
                self._screen._ws.api.gcode_script(f"MMU_SELECT TOOL={self.ui_sel_tool} QUIET=1")
        else:
            # At least include visual includes gate of interest
            self.update_status(self.ui_sel_tool)

        return False

    def select_tool(self, widget, param=0):
        mmu = self._printer.get_stat("mmu")
        num_gates = len(mmu["gate_status"])
        tool = mmu["tool"]

        if param < 0 and self.ui_sel_tool > self.min_tool:
            self.ui_sel_tool -= 1
            if self.ui_sel_tool == TOOL_GATE_UNKNOWN:
                self.ui_sel_tool = TOOL_GATE_BYPASS

            self.update_tool_buttons()
            self._schedule_gate_select()
            return

        elif param > 0 and self.ui_sel_tool < num_gates - 1:
            self.ui_sel_tool += 1
            if self.ui_sel_tool == TOOL_GATE_UNKNOWN:
                self.ui_sel_tool = 0

            self.update_tool_buttons()
            self._schedule_gate_select()
            return

        elif param == 0:
            if self._select_gate_timer is not None:
                GLib.source_remove(self._select_gate_timer)
                self._select_gate_timer = None

            if self.ui_sel_tool == TOOL_GATE_BYPASS:
                self._screen._ws.api.gcode_script("MMU_SELECT_BYPASS")
            elif self.ui_sel_tool != tool or mmu["filament"] != "Loaded":
                self._screen._ws.api.gcode_script(
                    f"MMU_CHANGE_TOOL TOOL={self.ui_sel_tool} QUIET=1"
                )

        self.update_tool_buttons()

    def select_unload_eject(self, widget):
        mmu = self._printer.get_stat("mmu")
        filament = mmu["filament"]
        if filament != "Unloaded":
            self._screen._ws.api.gcode_script("MMU_UNLOAD")
        else:
            self._screen._ws.api.gcode_script("MMU_EJECT")

    def select_picker(self, widget):
        # This is a multipurpose button to select subpanel or load bypass
        mmu = self._printer.get_stat("mmu")
        tool = mmu["tool"]
        if tool == TOOL_GATE_BYPASS:
            self._screen._ws.api.gcode_script("MMU_LOAD EXTRUDER_ONLY=1")
        else:
            self._screen.show_panel("mmu_picker", "MMU Tool Picker")

    def select_pause(self, widget):
        self._screen._ws.api.gcode_script("MMU_PAUSE FORCE_IN_PRINT=1")

    def select_message(self, widget):
        last_toolchange = self._printer.get_stat("mmu", "last_toolchange")
        self._screen.show_last_popup_message(f"Last Toolchange: {last_toolchange}")

    def select_resume(self, widget):
        self._screen._ws.api.gcode_script("RESUME")

    def select_unlock(self, widget):
        self._screen._ws.api.gcode_script("MMU_UNLOCK")

    def update_enabled(self):
        enabled = self._printer.get_stat("mmu", "enabled")
        if not self.show_spool_tray:
            for i in range(5):
                name = f"status{i + 1}"
                if enabled:
                    self.labels[name].get_style_context().remove_class("mmu_disabled_text")
                else:
                    self.labels[name].get_style_context().add_class("mmu_disabled_text")
        else:
            self.labels["spool_frame"].set_sensitive(enabled)

    def update_tool(self):
        mmu = self._printer.get_stat("mmu")
        tool = mmu["tool"]
        next_tool = mmu["next_tool"]
        last_tool = mmu["last_tool"]
        sync_drive = mmu["sync_drive"]
        filament = mmu["filament"]

        # Tool text ----------
        if next_tool != TOOL_GATE_UNKNOWN:
            # Change in progress
            self.labels["tool_label"].get_style_context().remove_class("mmu_tool_text")  # Smaller

            if last_tool >= 0 and last_tool != next_tool:
                text = f"T{last_tool}"
            elif last_tool == TOOL_GATE_BYPASS:
                text = "Byp"
            elif last_tool == TOOL_GATE_UNKNOWN:
                text = "T?"
            else:
                text = ""

            if next_tool >= 0:
                text += f">T{next_tool}"

        else:
            self.labels["tool_label"].get_style_context().add_class("mmu_tool_text")  # Larger

            if tool >= 0:
                text = f"T{tool}"
            elif tool == TOOL_GATE_BYPASS:
                text = "Byp"
            elif tool == TOOL_GATE_UNKNOWN:
                text = "T?"
            else:
                text = ""

        self.labels["tool_label"].set_text(text)

        # Extruder sync drive status --------
        if sync_drive:
            self.labels["tool_icon"].set_from_pixbuf(self.labels["sync_drive_pixbuf"])
        else:
            self.labels["tool_icon"].set_from_pixbuf(self.labels["tool_icon_pixbuf"])

        # Adjust buttons (class display) ---------
        if tool == TOOL_GATE_BYPASS:
            self.labels["picker"].set_image(self.labels["load_bypass_img"])
            self.labels["picker"].set_label("Load")
            self.labels["unload"].set_image(self.labels["unload_bypass_img"])
            self.labels["unload"].set_label("Unload")

        else:
            self.labels["picker"].set_image(self.labels["tool_picker_img"])
            self.labels["picker"].set_label("Tools...")

            if filament != "Unloaded":
                self.labels["unload"].set_image(self.labels["unload_img"])
                self.labels["unload"].set_label("Unload")
            else:
                self.labels["unload"].set_image(self.labels["eject_img"])
                self.labels["unload"].set_label("Eject")

    def update_extruder_temp(self):
        current_extruder = self._printer.get_stat("toolhead", "extruder")
        temp = float(self._printer.get_stat(current_extruder, "temperature"))
        can_extrude = bool(self._printer.get_stat(current_extruder, "can_extrude"))
        self.labels["tool_badge"].set_label(f"{temp:.0f}°C")
        if not can_extrude:
            self.labels["tool_badge"].get_style_context().add_class("mmu_tool_badge_warning")
        else:
            self.labels["tool_badge"].get_style_context().remove_class("mmu_tool_badge_warning")

    def update_tool_buttons(self, tool_sensitive=True):
        mmu = self._printer.get_stat("mmu")
        num_gates = len(mmu["gate_status"])
        tool = mmu["tool"]
        filament = mmu["filament"]
        action = mmu["action"]

        # Set sensitivity of +/- buttons
        if (tool == TOOL_GATE_BYPASS and filament == "Loaded") or not tool_sensitive:
            self.labels["t_decrease"].set_sensitive(False)
            self.labels["t_increase"].set_sensitive(False)
        else:
            if self.ui_sel_tool == self.min_tool:
                self.labels["t_decrease"].set_sensitive(False)
            else:
                self.labels["t_decrease"].set_sensitive(True)

            if self.ui_sel_tool == num_gates - 1:
                self.labels["t_increase"].set_sensitive(False)
            else:
                self.labels["t_increase"].set_sensitive(True)

        # Set load button image and text (classic view)
        if action == "Idle":
            if self.ui_sel_tool >= 0:
                self.labels["tool"].set_label(f"T{self.ui_sel_tool}")
                if mmu["tool"] == self.ui_sel_tool and filament == "Loaded":
                    self.labels["tool"].set_sensitive(False)
                else:
                    self.labels["tool"].set_sensitive(tool_sensitive)
            elif self.ui_sel_tool == TOOL_GATE_BYPASS:
                self.labels["tool"].set_label("Bypass")
                self.labels["tool"].set_sensitive(tool_sensitive)
            else:
                self.labels["tool"].set_label("n/a")
                self.labels["tool"].set_sensitive(tool_sensitive)
        else:
            self.labels["tool"].set_label(action[:11])
            self.labels["tool"].set_sensitive(False)

        if self.ui_sel_tool == TOOL_GATE_BYPASS:
            self.labels["tool"].set_image(self.labels["select_bypass_img"])
        else:
            self.labels["tool"].set_image(self.labels["tool_img"])

    def update_flowguard(self):
        mmu = self._printer.get_stat("mmu")
        data = mmu["flowguard"]
        flowrate = mmu["sync_feedback_flow_rate"]

        gauge = self.labels.get("flowguard_gauge")
        if gauge:
            gauge.update(data, flowrate)

        # Update frame heading
        enabled = data["enabled"]
        self.labels["flowguard_frame"].set_sensitive(enabled)

    def update_encoder(self):
        data = self.get_encoder_data()

        # Encoder pos is displayed in filament position status
        self.update_movement(data["encoder_pos"])

        gauge = self.labels.get("encoder_gauge")
        if gauge:
            gauge.update(data)

        # Update frame heading
        detection_mode = data["detection_mode"]
        enabled = data["enabled"]
        if detection_mode == 2:
            mode_str = "Encoder (Auto)"
        elif detection_mode == 1:
            mode_str = "Encoder (Manual)"
        else:
            mode_str = "Encoder (Off)"
        self.labels["encoder_frame"].set_label(f"{mode_str}")
        self.labels["encoder_frame"].set_sensitive(detection_mode and enabled)

    def update_spool_details(self):
        mmu = self._printer.get_stat("mmu")
        self.labels["spool_details"].set_gate(mmu["gate"])

    def update_movement(self, encoder_position=None):
        # Supports classic and visual layouts
        mmu = self._printer.get_stat("mmu")
        print_state = mmu["print_state"]
        action = mmu["action"]
        filament = mmu["filament"]

        filament_position = mmu["filament_position"]
        filament_text = f"{filament_position:.1f}mm"
        encoder_text = f" (e:{int(encoder_position)}mm)" if encoder_position is not None else ""

        if print_state in {"complete", "error", "cancelled", "started"}:
            label = print_state.capitalize()
        elif action == "Idle":
            label = (
                "Filament: Unloaded"
                if filament == "Unloaded"
                else f"Filament: {filament_text}{encoder_text}"
            )
        elif action in {"Loading", "Unloading"}:
            label = f"{action}: {filament_text}"
        else:
            label = action

        if self.show_spool_tray:
            self.labels["spool_frame"].set_label(label)
        else:
            self.labels["filament"].set_label(label)

    def update_filament_status(self):
        # Supports classic and visual layouts
        if not mmu_status_ready(self._printer):  # Happy Hare
            return
        if self.markup_filament:
            self.labels["filament_pos"].set_markup(
                self.get_filament_text(markup=True, bold=self.bold_filament)
            )
        else:
            self.labels["filament_pos"].set_label(self.get_filament_text(bold=self.bold_filament))

    def update_status(self, show_gate=None):
        # Supports classic and visual layouts
        if not mmu_status_ready(self._printer):  # Happy Hare
            return

        if not self.show_spool_tray:
            text, current_unit_name, multi_tool = self.get_status_text(
                show_gate=show_gate, markup=self.markup_status
            )
            for i in range(4):
                name = f"status{i + 1}"
                if self.markup_status:
                    self.labels[name].set_markup(text[i])
                else:
                    self.labels[name].set_label(text[i])

            self.labels["manage_title"].set_label(current_unit_name)
        else:
            self.labels["spool_tray"].refresh()

            # Update unit name
            mmu = self._printer.get_stat("mmu")
            mmu_machine = self._printer.get_stat("mmu_machine")
            unit_index = mmu.get("unit")
            unit = mmu_machine.get(f"unit_{unit_index}")
            if unit:
                current_unit_name = unit.get("display_name") or unit.get("name")
                current_unit_name = current_unit_name[:1].upper() + current_unit_name[1:]
                self.labels["manage_title"].set_label(current_unit_name)

    # Dynamically update button sensitivity based on state
    def update_active_buttons(self):
        mmu = self._printer.get_stat("mmu")
        mmu_print_state = mmu["print_state"]
        printing = mmu_print_state in ("started", "printing")
        enabled = mmu["enabled"]
        tool = mmu["tool"]
        action = mmu["action"]
        filament = mmu["filament"]
        ui_state = []
        self._update_notebook_corner_pages()
        if enabled:
            if mmu_print_state in ("pause_locked", "paused"):
                ui_state.append(mmu_print_state)
            elif mmu_print_state in ("started", "printing"):
                ui_state.append("printing")
                self._screen.clear_last_popup_message()
            else:
                ui_state.append("idle")
            if tool == TOOL_GATE_BYPASS:
                if filament == "Loaded":
                    ui_state.append("bypass_loaded")
                elif filament == "Unloaded":
                    ui_state.append("bypass_unloaded")
                else:
                    ui_state.append("bypass_unknown")
            elif tool >= 0:
                if filament == "Loaded":
                    ui_state.append("tool_loaded")
                elif filament == "Unloaded":
                    ui_state.append("tool_unloaded")
                else:
                    ui_state.append("tool_unknown")
            if not self._screen.have_last_popup_message():
                ui_state.append("no_message")

            if (
                "paused" not in ui_state and "pause_locked" not in ui_state
            ) or "no_message" in ui_state:
                self.labels["pause_layer"].set_current_page(0)  # Pause button
            else:
                self.labels["pause_layer"].set_current_page(1)  # Recall last error

            if action != "Idle" and action != "Unknown":
                ui_state.append("busy")
        else:
            ui_state.append("disabled")
            if not printing:
                manage_page = self._notebook_corner_pages["manage"]
                self.labels["notebook_corner"].set_current_page(manage_page)
                self._update_notebook_corner_indicator()
            self.labels["t_increase"].set_sensitive(False)
            self.labels["t_decrease"].set_sensitive(False)

        for label in self.btn_states["all"]:
            sensitive = True
            for state in ui_state:
                if label not in self.btn_states[state]:
                    sensitive = False
                    break
            if sensitive:
                self.labels[label].set_sensitive(True)
            else:
                self.labels[label].set_sensitive(False)
            if label == "tool":
                tool_sensitive = sensitive
        self.update_tool_buttons(tool_sensitive)

    def get_status_text(self, show_gate=None, markup=False):
        mmu = self._printer.get_stat("mmu")
        gate_status = mmu["gate_status"]
        gate_selected = mmu["gate"]
        gate_color = mmu["gate_color"]

        unit_selected = mmu.get("unit")
        display_limit = 13  # Max number of gate "columns" to display (includes bypass and gaps)

        if unit_selected is not None:
            mmu_machine = self._printer.get_stat("mmu_machine")

            gate_indices = []
            bypass_found = False

            for unit_index in range(mmu_machine["num_units"]):
                if gate_indices:
                    gate_indices.append(None)  # Unit separator

                unit = mmu_machine[f"unit_{unit_index}"]
                first_gate = unit["first_gate"]
                num_gates = unit["num_gates"]

                gate_indices.extend(range(first_gate, first_gate + num_gates))

                if unit.get("has_bypass", False):
                    gate_indices.append(TOOL_GATE_BYPASS)
                    bypass_found = True

                if unit_index == unit_selected:
                    current_unit_name = unit.get("display_name") or unit.get("name")

            if not bypass_found:
                gate_indices.append(None)
                gate_indices.append(TOOL_GATE_BYPASS)

        else:
            # Early v3 single fixed unit
            unit_selected = 0
            first_gate = 0
            num_gates = len(gate_status)
            current_unit_name = "Unit0"

        # Format unit name
        current_unit_name = current_unit_name[:1].upper() + current_unit_name[1:]

        if show_gate is None:
            show_gate = gate_selected

        # Trim displayed gates to the display limit
        display_offset = 0
        if len(gate_indices) > display_limit:
            try:
                selected_idx = gate_indices.index(show_gate)
            except ValueError:
                display_offset = 0
                display_gate_indices = gate_indices[:display_limit]
            else:
                display_offset = max(0, selected_idx - display_limit // 2)
                display_offset = min(display_offset, len(gate_indices) - display_limit)
                display_gate_indices = gate_indices[display_offset : display_offset + display_limit]
        else:
            display_gate_indices = gate_indices

        multi_tool = False
        msg_gates = ""
        msg_tools = ""
        msg_avail = ""
        msg_selct = ""

        if len(gate_indices) <= 10:
            msg_gates += "Gates "
            msg_tools += "Tools "
            msg_avail += "Avail "
            msg_selct += "Selct "

        for i, g in enumerate(display_gate_indices):
            full_idx = display_offset + i
            prev_g = gate_indices[full_idx - 1] if full_idx > 0 else None
            next_g = gate_indices[full_idx + 1] if full_idx + 1 < len(gate_indices) else None
            at_unit_start = prev_g is None
            at_unit_end = next_g is None

            if g is None:
                # Unit separator: 3-character spacing
                msg_gates += "│  "
                msg_tools += "│  "
                msg_avail += "│  "
                msg_selct += "│  " if gate_selected == prev_g else "╛  "
                continue

            if g == TOOL_GATE_BYPASS:
                msg_gates += "│Byp"
                msg_tools += "│ - "
                msg_avail += "│   "

            else:
                # Regular gate
                color = MmuUtils.get_rgb_color(gate_color[g])
                filament_icon = (
                    ("█") if not markup or color == "" else (f"<span color='{color}'>█</span>")
                )
                msg_gates += ("│#%d " % g)[:4]

                if gate_status[g] in (GATE_AVAILABLE, GATE_AVAILABLE_FROM_BUFFER):
                    avail = filament_icon
                elif gate_status[g] == GATE_EMPTY:
                    avail = " "
                else:
                    avail = "?"
                msg_avail += f"│ {avail} "

                # Find tool(s) associated with gate
                tool_str = self.get_tools_for_gate_str(g)
                msg_tools += f"│{tool_str:<3}"

            # Selected ("open") gate
            if gate_selected == g:
                icon = (
                    " "
                    if g == TOOL_GATE_BYPASS
                    else filament_icon
                    if gate_status[g] in (GATE_AVAILABLE, GATE_AVAILABLE_FROM_BUFFER)
                    else " "
                    if gate_status[g] == GATE_EMPTY
                    else "?"
                )
                msg_selct += (
                    ("╡ %s " % icon)
                    if not (at_unit_start or gate_selected == prev_g)
                    else ("│ %s " % icon)
                )
            else:
                msg_selct += (
                    "╞═══"
                    if gate_selected != GATE_UNKNOWN and gate_selected == prev_g
                    else "╘═══"
                    if at_unit_start
                    else "╧═══"
                )

        if g is not None:
            msg_gates += "│"
            msg_tools += "│"
            msg_avail += "│"
            msg_selct += "│" if gate_selected == g else "╛" if at_unit_end else "╧"

        return [msg_gates, msg_tools, msg_avail, msg_selct], current_unit_name, multi_tool

    def get_filament_text(self, markup=False, bold=False):
        mmu = self._printer.get_stat("mmu")
        pos = mmu["filament_pos"]
        direction = mmu["filament_direction"]
        gate = mmu["gate"]
        gate_color = mmu["gate_color"]
        gate_status = mmu["gate_status"][gate] if gate >= 0 else GATE_UNKNOWN

        # Old filament in extruder: an unknown color is empty, drawn in the default grey.
        # The fragment was reported as filament_remaining before Happy Hare v4.3
        has_residual = bool(mmu.get("filament_cut_fragment", mmu.get("filament_remaining")))
        unknown_color = NO_FILAMENT_COLOR.lstrip("#")
        residual_filament_color = mmu.get("filament_remaining_color") or unknown_color

        unit = self.get_mmu_unit(gate)
        cs = None
        if unit is not None:
            unit_name = unit["name"]
            cs = self._printer.get_config_section(f"mmu_unit_parameters {unit_name}")
        if not cs:
            # V3...
            cs = self._printer.get_config_section("mmu")
        if not cs:
            return "Unknown"
        gate_homing_endstop = cs.get("gate_homing_endstop")
        if gate_homing_endstop is None:
            raise KeyError("gate_homing_endstop not found in mmu_parameters or mmu config")

        space = "┈"
        gate_mark = "┤"
        empty_sensor = "◯"
        trig_sensor = "◉"
        residual_line = "═"

        if bold:
            home, line, arrow = "▌", "█", "▌"
        else:
            home, line, arrow = "┫", "━", "▶"

        # Placeholder for a literal filament tip that must survive the pass that
        # suppresses a second tip when a home marker is present elsewhere.
        tip_override = "\x00"

        # Helpers --------

        def past(target_pos):
            # A genuinely empty gate has nothing to show as already passed.
            if pos <= FILAMENT_POS_UNLOADED and gate_empty():
                return space
            return arrow if pos >= target_pos else space

        def homed_segment(target_pos, label):
            if pos > target_pos:
                return arrow + label + arrow
            if pos == target_pos:
                return home + label + space
            return space + label + space

        def pad(target_pos, length):
            if pos > target_pos:
                return arrow * length
            if pos == target_pos:
                left = length - length // 2
                right = length // 2
                return arrow * left + space * right
            return space * length

        def optional_sensor(sensor, target_pos, width=3):
            if self.has_sensor(sensor):
                marker = trig_sensor if self.check_sensor(sensor) else empty_sensor
                return homed_segment(target_pos, marker)
            return pad(target_pos, width)

        # Physical order of the gate-area endstops, gate-ward to extruder-ward.
        gate_sensor_order = (
            SENSOR_EXIT_PREFIX,
            SENSOR_SHARED_EXIT,
            SENSOR_ENCODER,
            SENSOR_EXTRUDER_ENTRY,
        )
        per_gate_sensors = (SENSOR_EXIT_PREFIX, SENSOR_SHARED_EXIT)

        def furthest_triggered_gate_sensor_index():
            index = -1
            for sensor in per_gate_sensors:
                if self.has_sensor(sensor) and self.check_sensor(sensor):
                    index = max(index, gate_sensor_order.index(sensor))
            return index

        def parked_forward_cap():
            if self.check_sensor(SENSOR_ENTRY_PREFIX) is False:
                return -1
            for index, sensor in enumerate(gate_sensor_order):
                if self.has_sensor(sensor):
                    return index - 1
            return len(gate_sensor_order) - 1

        def gate_empty():
            # Real per-gate sensor evidence overrides a possibly stale gate map.
            if gate_status != GATE_EMPTY:
                return False
            if self.check_sensor(SENSOR_ENTRY_PREFIX) is True:
                return False
            if self.check_sensor(SENSOR_EXIT_PREFIX) is True:
                return False
            return True

        def passed_gate_sensor(sensor):
            if pos in (FILAMENT_POS_UNLOADED, FILAMENT_POS_UNKNOWN):
                if furthest_triggered_gate_sensor_index() > gate_sensor_order.index(sensor):
                    return True
                if pos != FILAMENT_POS_UNLOADED:
                    return False
                return not gate_empty() and parked_forward_cap() >= gate_sensor_order.index(sensor)
            if pos > FILAMENT_POS_HOMED_GATE:
                return True
            if pos == FILAMENT_POS_HOMED_GATE:
                try:
                    return gate_sensor_order.index(gate_homing_endstop) > gate_sensor_order.index(
                        sensor
                    )
                except ValueError:
                    return True
            return False

        def reached_gate_sensor(sensor):
            if pos in (FILAMENT_POS_UNLOADED, FILAMENT_POS_UNKNOWN):
                if self.has_sensor(sensor) and self.check_sensor(sensor):
                    return True
                if furthest_triggered_gate_sensor_index() >= gate_sensor_order.index(sensor):
                    return True
                if pos != FILAMENT_POS_UNLOADED:
                    return False
                return not gate_empty() and parked_forward_cap() >= gate_sensor_order.index(sensor)
            if pos > FILAMENT_POS_HOMED_GATE:
                return True
            if pos == FILAMENT_POS_HOMED_GATE:
                try:
                    return gate_sensor_order.index(gate_homing_endstop) >= gate_sensor_order.index(
                        sensor
                    )
                except ValueError:
                    return True
            return False

        def homed_here(sensor):
            return pos == FILAMENT_POS_HOMED_GATE and gate_homing_endstop == sensor

        def with_home(fill, sensor):
            if homed_here(sensor) and fill:
                return fill[:-1] + home
            return fill

        def gate_presence_marker():
            if pos <= FILAMENT_POS_UNLOADED and gate_empty():
                return space
            return arrow

        def entry_marker():
            if self.has_sensor(SENSOR_ENTRY_PREFIX):
                return trig_sensor if self.check_sensor(SENSOR_ENTRY_PREFIX) else empty_sensor
            return gate_presence_marker()

        def gate_sensor_marker(sensor):
            if self.has_sensor(sensor):
                return trig_sensor if self.check_sensor(sensor) else empty_sensor
            return arrow if passed_gate_sensor(sensor) else space

        def gate_sensor_gap(sensor, width=2):
            if passed_gate_sensor(sensor):
                return arrow * width
            if pos in (FILAMENT_POS_UNLOADED, FILAMENT_POS_UNKNOWN) and reached_gate_sensor(sensor):
                left = width - width // 2
                right = width // 2
                return arrow * left + space * right
            return space * width

        def entry_exit_gap(width=2):
            if pos <= FILAMENT_POS_UNLOADED and gate_empty():
                return space * width
            if pos in (FILAMENT_POS_UNLOADED, FILAMENT_POS_UNKNOWN) and not reached_gate_sensor(
                SENSOR_EXIT_PREFIX
            ):
                if self.check_sensor(SENSOR_ENTRY_PREFIX) is not True:
                    return space * width
                left = width - width // 2
                right = width // 2
                return arrow * left + space * right
            return arrow * width

        def gate_area_segment():
            encoder_approach = with_home(gate_sensor_gap(SENSOR_SHARED_EXIT), SENSOR_ENCODER)
            if pos == FILAMENT_POS_UNLOADED and self.has_encoder():
                encoder_approach = encoder_approach[:-1] + space

            return (
                gate_presence_marker()
                + entry_marker()
                + with_home(entry_exit_gap(), SENSOR_EXIT_PREFIX)
                + gate_sensor_marker(SENSOR_EXIT_PREFIX)
                + with_home(gate_sensor_gap(SENSOR_EXIT_PREFIX), SENSOR_SHARED_EXIT)
                + gate_sensor_marker(SENSOR_SHARED_EXIT)
                + encoder_approach
            )

        def nozzle_segment():
            if pos >= FILAMENT_POS_LOADED:
                return arrow + home + "Nz" + tip_override
            if has_residual:
                return residual_line + gate_mark + "Nz"
            return space + gate_mark + "Nz"

        def buffer_segment():
            t_sensor = self.check_sensor(SENSOR_TENSION)
            c_sensor = self.check_sensor(SENSOR_COMPRESSION)
            sf_state = mmu.get("sync_feedback_state")
            sf_value = mmu.get("sync_feedback_bias_modelled")

            sf_char = "?"
            if sf_state == "disabled":
                sf_char = "x"
            if sf_state == "inactive":
                sf_char = " "
            if sf_state == "compressed":
                sf_char = "C"
            if sf_state == "tension":
                sf_char = "T"
            if sf_state == "neutral":
                if self.has_sensor(SENSOR_PROPORTIONAL) and sf_value is not None:
                    self._last_sync_feedback_bias_rounded = round(sf_value, 1)
                    return f"[{f'{sf_value: .1f}'.ljust(5)}]"
                sf_char = "N"

            if c_sensor:
                return f"[ ▷{sf_char}◁ ]"
            elif t_sensor:
                return f" [◁{sf_char}▷] "
            return f" [ {sf_char} ] "

        # Impl --------

        bowden_length = 14
        bowden_half = bowden_length // 2

        encoder_ref_pos = (
            FILAMENT_POS_START_BOWDEN
            if gate_homing_endstop == SENSOR_ENCODER
            else FILAMENT_POS_IN_BOWDEN
        )
        encoder_char = "ê" if pos >= encoder_ref_pos or homed_here(SENSOR_ENCODER) else "e"
        encoder_overshoots = self.has_encoder() and homed_here(SENSOR_ENCODER)

        parts = [
            gate_area_segment(),
            (
                encoder_char
                + (tip_override if encoder_overshoots else past(encoder_ref_pos))
                + past(encoder_ref_pos)
                if self.has_encoder()
                else past(encoder_ref_pos) * 3
            ),
            past(FILAMENT_POS_IN_BOWDEN) * max(0, bowden_half - 2),
            (buffer_segment() if self.has_buffer() else pad(FILAMENT_POS_IN_BOWDEN, 7)),
            past(FILAMENT_POS_END_BOWDEN) * max(0, bowden_half - 2),
            optional_sensor(SENSOR_EXTRUDER_ENTRY, FILAMENT_POS_HOMED_ENTRY),
            homed_segment(FILAMENT_POS_HOMED_EXTRUDER, "Ex"),
            past(FILAMENT_POS_EXTRUDER_ENTRY),
            optional_sensor(SENSOR_TOOLHEAD, FILAMENT_POS_HOMED_TS),
            past(FILAMENT_POS_IN_EXTRUDER),
            nozzle_segment(),
        ]

        is_empty = pos == FILAMENT_POS_UNLOADED and gate_status == GATE_EMPTY

        if pos == FILAMENT_POS_LOADED:
            parts.append(" LOADED")
        elif pos == FILAMENT_POS_UNLOADED:
            parts.append(" EMPTY" if is_empty else " UNLOADED")
        elif pos == FILAMENT_POS_UNKNOWN:
            parts.append(" UNKNOWN")
        elif direction == DIRECTION_LOAD:
            parts.append(" ▷▷▷")
        elif direction == DIRECTION_UNLOAD:
            parts.append(" ◁◁◁")

        visual = "".join(parts)

        last_home = visual.rfind(home)
        last_arrow = visual.rfind(arrow)

        visual = visual.replace(arrow, line)

        if last_arrow != -1 and last_home == -1:
            visual = visual[:last_arrow] + arrow + visual[last_arrow + 1 :]

        visual = visual.replace(tip_override, line if bold else arrow)

        # Post process filament color
        if markup and gate >= 0:
            if has_residual:
                rgb_hex = MmuUtils.get_rgb_color(residual_filament_color)
                if rgb_hex:
                    visual = self._add_color_markup(visual, rgb_hex, residual_line)
            else:
                # No special color treatment
                visual = visual.replace(residual_line, line)

            rgb_hex = MmuUtils.get_rgb_color(gate_color[gate])
            if rgb_hex:
                visual = self._add_color_markup(visual, rgb_hex, line)

            # Get rid of special residual filament character
            visual = visual.replace(residual_line, line)
        return visual

    def _add_color_markup(self, text, color, *chars):
        chars = set(chars)

        result = []
        in_markup = False

        for ch in text:
            should_markup = ch in chars

            if should_markup and not in_markup:
                result.append(f"<span color='{color}'>")
                in_markup = True
            elif not should_markup and in_markup:
                result.append("</span>")
                in_markup = False

            result.append(ch)

        if in_markup:
            result.append("</span>")

        return "".join(result)


# -------------------------------------------------------------------------------------------
# MMU SPOOL TRAY WIDGET
# -------------------------------------------------------------------------------------------


class MmuSpoolTray(Gtk.DrawingArea):
    def __init__(self, printer, panel):
        super().__init__()
        self._printer = printer
        self._panel = panel
        self._items = None

        # Spool images are always cached
        self._spool_cache = {}

        # MMU unit display can optionally be cached
        self._enable_render_cache = True
        self._render_cache = None
        self._render_cache_key = None
        self._viewport_surface = None

        # Pop-up menus support
        self._hitboxes = []  # list of (gate, x, y, w, h)
        self._popover = None
        self._popover_timeout_id = None

        # Drag scrolling
        self._scroll_x = 0
        self._pending_gate_scroll = None
        self._drag_active = False
        self._drag_start_x = 0
        self._drag_start_y = 0
        self._drag_start_scroll_x = 0

        self.add_events(
            Gdk.EventMask.BUTTON_PRESS_MASK
            | Gdk.EventMask.BUTTON_RELEASE_MASK
            | Gdk.EventMask.POINTER_MOTION_MASK
            | Gdk.EventMask.SCROLL_MASK
        )
        self.connect("button-press-event", self._on_button_press)
        self.connect("button-release-event", self._on_button_release)
        self.connect("motion-notify-event", self._on_motion)
        self.connect("scroll-event", self._on_scroll)

        self.set_app_paintable(True)
        self.connect("draw", self._draw)
        self.connect("size-allocate", self._on_size_allocate)

        # Pop-up menu construction ---------------

        self._popover = Gtk.Popover.new(self)
        self._popover.connect("show", self._on_popover_show)
        self._popover.connect("closed", self._on_popover_closed)
        self._popover.set_position(Gtk.PositionType.BOTTOM)
        self._popover.set_border_width(0)
        self._popover.get_style_context().add_class("mmu-popup")

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)

        # Menu header
        header = Gtk.EventBox()
        header.get_style_context().add_class("mmu-popup-header")
        self._popover_title = Gtk.Label()
        self._popover_title.set_xalign(0.0)
        header.add(self._popover_title)

        box.pack_start(header, False, False, 0)

        # Action buttons
        button_grid = Gtk.Grid()
        button_grid.set_row_spacing(4)
        button_grid.set_column_spacing(4)
        button_grid.set_margin_top(4)
        button_grid.set_margin_bottom(4)
        button_grid.set_margin_start(4)
        button_grid.set_margin_end(4)
        button_grid.set_column_homogeneous(True)

        lbl = self._panel.labels
        button_grid.attach(lbl["menu_select"], 0, 0, 1, 1)
        button_grid.attach(lbl["menu_check"], 1, 0, 1, 1)
        button_grid.attach(lbl["menu_preload"], 2, 0, 1, 1)
        button_grid.attach(lbl["menu_load"], 0, 1, 1, 1)
        button_grid.attach(lbl["menu_unload"], 1, 1, 1, 1)
        button_grid.attach(lbl["menu_eject"], 2, 1, 1, 1)

        self._popover_gate = None
        lbl["menu_select"].connect("clicked", self._on_gate_menu_clicked, "select")
        lbl["menu_preload"].connect("clicked", self._on_gate_menu_clicked, "preload")
        lbl["menu_load"].connect("clicked", self._on_gate_menu_clicked, "load")
        lbl["menu_unload"].connect("clicked", self._on_gate_menu_clicked, "unload")
        lbl["menu_eject"].connect("clicked", self._on_gate_menu_clicked, "eject")
        lbl["menu_check"].connect("clicked", self._on_gate_menu_clicked, "check")

        box.pack_start(button_grid, False, False, 0)
        self._popover.add(box)
        self._button_handlers = {}

    def do_get_preferred_height(self):
        return (72, 128)  # minimum, natural

    def refresh(self):
        self._items = self._build_items()
        self.queue_draw()

    def _build_items(self):
        if not mmu_status_ready(self._printer):  # Happy Hare
            return []
        mmu = self._printer.get_stat("mmu")
        gate_status = mmu["gate_status"]
        gate_color = mmu["gate_color"]
        gate_spool_id = mmu["gate_spool_id"]
        selected_gate = mmu["gate"]
        ttg_map = mmu["ttg_map"]
        espooler = mmu.get("espooler") or [None] * len(gate_status)

        def build_gate(g):
            spool_id = gate_spool_id[g]
            spool = self._panel.spools.get(str(spool_id))
            percent = None

            if spool:
                remaining_weight = getattr(spool, "remaining_weight", 0)
                total_weight = (
                    getattr(spool, "initial_weight", None)
                    or getattr(getattr(spool, "filament", None), "weight", 0)
                    or 0
                )

                percent = (
                    max(0, min(100, round(remaining_weight / total_weight * 100)))
                    if total_weight > 0
                    else 0
                )

            return self._gate_item(
                gate=g,
                tool=ttg_map[g],
                status=gate_status[g],
                color=gate_color[g],
                selected_gate=selected_gate,
                percent=percent,
                espooler=espooler[g],
            )

        groups = []

        if mmu.get("unit") is not None:
            machine = self._printer.get_stat("mmu_machine")
            has_bypass = False

            for unit_index in range(machine["num_units"]):
                unit = machine[f"unit_{unit_index}"]
                first = unit["first_gate"]
                count = unit["num_gates"]

                group = [build_gate(g) for g in range(first, first + count)]

                if unit.get("has_bypass", False):
                    group.append(self._bypass_item(selected_gate))
                    has_bypass = True

                groups.append(group)

            if not has_bypass:
                groups.append([self._bypass_item(selected_gate)])

        else:
            groups.append([build_gate(g) for g in range(len(gate_status))])

        return groups

    def _gate_item(self, gate, tool, status, color, selected_gate, percent, espooler):
        return {
            "gate": gate,
            "tool": tool,
            "color": MmuUtils.get_rgb_color(color) or NO_FILAMENT_COLOR,
            "empty": status == GATE_EMPTY,
            "selected": gate == selected_gate,
            "status": status,
            "percent": percent,
            "espooler": espooler,
        }

    def _bypass_item(self, selected_gate):
        return {
            "gate": TOOL_GATE_BYPASS,
            "tool": TOOL_GATE_BYPASS,
            "color": NO_FILAMENT_COLOR,
            "empty": False,
            "selected": selected_gate == TOOL_GATE_BYPASS,
            "status": GATE_EMPTY,
            "percent": None,
            "espooler": None,
        }

    def _draw(self, widget, cr):
        alloc = self.get_allocation()
        width = alloc.width
        height = alloc.height

        if self._items is None:
            self._items = self._build_items()

        groups = self._items
        total_spools = sum(len(g) for g in groups)
        if total_spools == 0:
            return False

        layout = self._get_layout(width, height)

        spool_h = layout["spool_h"]
        spool_w = layout["spool_w"]
        tray_pad_ratio = layout["tray_pad_ratio"]
        group_gap = layout["group_gap"]
        margin = layout["margin"]
        top_margin = layout["top_margin"]
        bottom_margin = layout["bottom_margin"]
        slot_w = layout["slot_w"]
        scroll_pad = layout["scroll_pad"]
        spool_cy = layout["spool_cy"]
        tray_top = layout["tray_top"]
        tray_h = layout["tray_h"]

        viewport_w = width - margin * 2

        tray_pad = slot_w * tray_pad_ratio

        content_w = (
            total_spools * slot_w
            + max(0, len(groups) - 1) * (group_gap + 2 * tray_pad)
            + scroll_pad * 2
        )

        max_scroll_x = max(0, content_w - viewport_w)
        self._scroll_x = max(0, min(self._scroll_x, max_scroll_x))

        # To make rendering very efficient on rpi, cache the scrollable content
        # and reuse it until the underlying spool data or layout changes.
        # Scrolling only repositions the cached surface and rebuilds hitboxes;
        # it does not require the content to be redrawn.
        # Caching can be disabled by setting:
        #   self._enable_render_cache = False
        # Note: this key must include every value that affects the rendered
        #       appearance. If it gets out of sync with update_status() or other
        #       state changes, the cached image can become stale.
        key = (
            width,
            height,
            tuple(
                tuple(
                    (
                        i["gate"],
                        i["tool"],
                        i["color"],
                        i["empty"],
                        i["selected"],
                        i["status"],
                        i["percent"],
                        i["espooler"],
                    )
                    for i in group
                )
                for group in groups
            ),
        )

        content_surface_w = max(1, int(math.ceil(content_w + margin * 2)))

        use_cache = self._enable_render_cache

        if use_cache and self._render_cache is not None and self._render_cache_key == key:
            surface = self._render_cache
        else:
            surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, content_surface_w, height)
            cache_cr = cairo.Context(surface)

            spool_start_x = margin + scroll_pad

            tray_rects = []
            lid_rects = []
            gate_badges = []

            cache_cr.save()
            cache_cr.rectangle(0, 0, content_surface_w, height)
            cache_cr.clip()

            x = spool_start_x

            for group in groups:
                group_start = x
                group_w = slot_w * len(group)

                positioned_items = []

                for item in group:
                    cx = x + slot_w / 2

                    # Lift selected spool upward from tray
                    selected_lift = spool_h * 0.05 if item["selected"] else 0
                    item_spool_cy = spool_cy - selected_lift

                    positioned_items.append((item, cx, item_spool_cy))
                    gate_badges.append((item, cx, tray_top, tray_h, slot_w, spool_h))

                    x += slot_w

                # Draw right-to-left so leftward spools visually overlap correctly.
                for item, cx, item_spool_cy in reversed(positioned_items):
                    self._draw_spool(
                        cache_cr,
                        cx,
                        item_spool_cy,
                        spool_w,
                        spool_h,
                        item["color"],
                        empty=item["empty"],
                        selected=item["selected"],
                        percent=item.get("percent"),
                        espooler=item.get("espooler"),
                    )

                tray_x = group_start - tray_pad
                tray_w = group_w + tray_pad * 2

                tray_rects.append((tray_x, tray_top, tray_w, tray_h))

                lid_top = top_margin
                lid_bottom = tray_top + tray_h * 0.15
                lid_height = lid_bottom - lid_top

                lid_rects.append((tray_x, lid_top, tray_w, lid_height, spool_h))

                x += group_gap + 2 * tray_pad

            # Draw glass lids after spools but before trays.
            for rect in lid_rects:
                self._draw_unit_lid(cache_cr, *rect)

            # Draw trays in foreground so they cover the lower part of the spools.
            for rect in tray_rects:
                self._draw_tray(cache_cr, *rect)

            # Draw gate badges on top of the tray.
            for item, cx, tray_top, tray_h, slot_w, spool_h in gate_badges:
                self._draw_gate_status(cache_cr, item, cx, tray_top, tray_h, slot_w, spool_h)

            cache_cr.restore()

            if use_cache:
                self._render_cache = surface
                self._render_cache_key = key
            else:
                self._render_cache = None
                self._render_cache_key = None

        # Rebuild hitboxes every draw because they depend on scroll position
        self._hitboxes.clear()

        x = margin + scroll_pad
        for group in groups:
            for item in group:
                hitbox_x = x - self._scroll_x
                hitbox_y = top_margin
                hitbox_w = slot_w
                hitbox_h = height - bottom_margin - hitbox_y

                visible_x = max(0, hitbox_x)
                visible_w = min(width, hitbox_x + hitbox_w) - visible_x

                if visible_w > 0:
                    self._hitboxes.append((item["gate"], visible_x, hitbox_y, visible_w, hitbox_h))

                x += slot_w

            x += group_gap

        # The widget should not change size, but this protects against size changes
        # by creating a new ImageSurface for fading only when necessary
        if (
            self._viewport_surface is None
            or self._viewport_surface.get_width() != width
            or self._viewport_surface.get_height() != height
        ):
            self._viewport_surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)

        viewport_surface = self._viewport_surface
        viewport_cr = cairo.Context(viewport_surface)

        # Clear previous frame
        viewport_cr.set_operator(cairo.OPERATOR_CLEAR)
        viewport_cr.paint()
        viewport_cr.set_operator(cairo.OPERATOR_OVER)

        viewport_cr.save()
        viewport_cr.rectangle(0, 0, width, height)
        viewport_cr.clip()

        viewport_cr.set_source_surface(surface, -self._scroll_x, 0)
        viewport_cr.paint()

        # Fade left/right edges when more content is available off-screen.
        fade_w = slot_w * 0.40
        fade_a = 0.95

        # Introduce fade progressively
        left_fade_a = fade_a * min(1.0, self._scroll_x / fade_w)
        right_fade_a = fade_a * min(1.0, (max_scroll_x - self._scroll_x) / fade_w)

        if self._scroll_x > 0:
            grad = cairo.LinearGradient(0, 0, fade_w, 0)
            grad.add_color_stop_rgba(0.00, 0, 0, 0, left_fade_a)
            grad.add_color_stop_rgba(1.00, 0, 0, 0, 0.00)

            viewport_cr.save()
            viewport_cr.rectangle(0, top_margin, fade_w, height - top_margin - bottom_margin)
            viewport_cr.clip()
            viewport_cr.set_operator(cairo.OPERATOR_DEST_OUT)
            viewport_cr.set_source(grad)
            viewport_cr.paint()
            viewport_cr.restore()

        if self._scroll_x < max_scroll_x:
            grad = cairo.LinearGradient(width - fade_w, 0, width, 0)
            grad.add_color_stop_rgba(0.00, 0, 0, 0, 0.00)
            grad.add_color_stop_rgba(1.00, 0, 0, 0, right_fade_a)

            viewport_cr.save()
            viewport_cr.rectangle(
                width - fade_w, top_margin, fade_w, height - top_margin - bottom_margin
            )
            viewport_cr.clip()
            viewport_cr.set_operator(cairo.OPERATOR_DEST_OUT)
            viewport_cr.set_source(grad)
            viewport_cr.paint()
            viewport_cr.restore()

        viewport_cr.restore()

        cr.save()
        cr.rectangle(0, 0, width, height)
        cr.clip()
        cr.set_source_surface(viewport_surface, 0, 0)
        cr.paint()
        cr.restore()

        return False

    # ---------------------------------------------------------------------------
    # Draw colored spool with annotions
    # ---------------------------------------------------------------------------

    def _draw_spool(
        self, cr, cx, cy, w, h, color, empty=False, selected=False, percent=None, espooler=None
    ):
        key = (round(w), round(h), color, empty, percent)
        surface = self._spool_cache.get(key)

        if surface is None:
            surface = cairo.ImageSurface(
                cairo.FORMAT_ARGB32,
                int(w + 14),
                int(h + 14),
            )
            c = cairo.Context(surface)
            c.translate(7, 7)
            self._render_spool(c, w, h, color, empty, percent)
            self._spool_cache[key] = surface

            if len(self._spool_cache) > 64:
                self._spool_cache.clear()

        cr.set_source_surface(surface, cx - w / 2 - 7, cy - h / 2 - 7)
        cr.paint()

        if espooler in ["rewind", "assist"]:
            self._draw_espooler_overlay(cr, cx, cy, w, h, espooler)

        if selected:
            # Lighted-from-below effect
            grad = cairo.RadialGradient(
                cx,
                cy + h * 0.40,
                h * 0.02,  # inner radius
                cx,
                cy + h * 0.28,
                h * 0.30,  # outer radius
            )
            grad.add_color_stop_rgba(0.00, 1.00, 1.00, 1.00, 0.90)  # pure white
            grad.add_color_stop_rgba(0.18, 1.00, 0.98, 0.88, 0.70)  # warm white
            grad.add_color_stop_rgba(0.45, 1.00, 0.90, 0.45, 0.35)  # warm yellow
            grad.add_color_stop_rgba(1.00, 1.00, 0.65, 0.00, 0.00)  # deep yellow, transparent

            cr.save()
            cr.arc(cx, cy + h * 0.08, h * 0.42, 0, math.tau)
            cr.clip()
            cr.set_source(grad)
            cr.paint()
            cr.restore()

    def _render_spool(self, cr, w, h, color, empty, percent):
        rgb_color = MmuUtils.get_rgb_color(color)  # #rrggbbaa form
        fr, fg, fb, fa = MmuUtils.parse_color(color)  # rgba tuple form
        filament_pct = 100
        if percent is not None:
            filament_pct = max(0, min(100, percent))

        # Cardboard colors
        cardboard = (0.70, 0.52, 0.30)
        cardboard_dark = (0.38, 0.25, 0.12)  # Recess on cardboard joins
        cardboard_edge = (0.20, 0.13, 0.06)

        spool_cx = w / 2

        body_w = w * 0.38  # width of filament
        body_x = spool_cx - body_w / 2

        left_x = body_x
        right_x = body_x + body_w

        outer_w = w * 0.16  # Orientation of spools to viewer
        outer_h = h * 0.88

        # Use the outer oval aspect ratio for all smaller ovals
        oval_ratio = outer_w / outer_h

        # Tube / center hole dimensions
        tube_h = outer_h * 0.38
        tube_w = tube_h * oval_ratio

        # Core rectangle
        core_y = h / 2 - tube_h / 2
        core_h = tube_h

        # Filament diameter varies with remaining amount.
        # 0%  = same height as the core/tube
        # 100% = slightly smaller than cardboard flange
        max_filament_h = outer_h * 0.8
        inner_h = tube_h + (max_filament_h - tube_h) * (filament_pct / 100)
        inner_w = (
            inner_h * oval_ratio * 0.75
        )  # * 0.75 provides more cardboard view for full filament in low resolution

        # Filament bulk rectangle matches the oval height.
        filament_h = inner_h
        filament_y = h / 2 - filament_h / 2

        # 1. Right cardboard oval (with edge)
        self._draw_oval(
            cr, right_x, h / 2, outer_w, outer_h, cardboard, cardboard_edge, stroke_width=2
        )

        # 2. Right core rounded tube end
        self._draw_oval(
            cr, right_x, h / 2, tube_w, tube_h, cardboard, cardboard_dark, stroke_width=2
        )

        # 3. Core body (rectangle)
        cr.set_source_rgb(*cardboard)
        cr.rectangle(body_x, core_y, body_w, core_h)
        cr.fill()

        if not empty:
            # 4. Filament oval on right face
            self._draw_oval(
                cr,
                right_x,
                h / 2,
                inner_w,
                inner_h,
                (fr, fg, fb, fa),
                cardboard_dark,
                stroke_width=3,
            )

            # 5. Filament body (rectangle)
            cr.set_source_rgba(fr, fg, fb, fa)
            cr.rectangle(body_x, filament_y, body_w, filament_h)
            cr.fill()

        # 6. Left cardboard oval
        self._draw_oval(cr, left_x, h / 2, outer_w, outer_h, cardboard, cardboard_edge)

        # 7. Left black hole
        self._draw_oval(cr, left_x, h / 2, tube_w, tube_h, (0.03, 0.025, 0.02), cardboard_edge)

        # 8. Percent text on filament body
        if not empty and percent is not None and filament_pct > 0:
            label = f"{percent}%"
            cr.save()
            cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
            font_size = max(6, min(body_w * 0.25, filament_h * 0.19))
            cr.set_font_size(font_size)
            text_cx = spool_cx + body_w * 0.18
            xb, yb, tw, th, xa, ya = cr.text_extents(label)

            contrast_color = MmuUtils.filament_text_color(rgb_color)
            cr.set_source_rgba(*contrast_color)
            cr.move_to(
                text_cx - tw / 2 - xb,
                h / 2 - th / 2 - yb,
            )
            cr.show_text(label)
            cr.restore()

    # ---------------------------------------------------------------------------
    # Draw espooler movement arrows
    # ---------------------------------------------------------------------------

    def _draw_espooler_overlay(self, cr, cx, cy, w, h, direction):
        if direction not in ("rewind", "assist"):
            return

        arrow_scale = h * 0.0038

        # Position relative to spool center.
        x_off = w * 0.06
        y_off = h * 0.24

        cr.save()

        if direction == "rewind":
            # Down arrow
            cr.translate(cx + x_off, cy - y_off)
            cr.rotate(math.pi / 2)
            cr.scale(arrow_scale, arrow_scale)
        else:
            # Up arrow
            cr.translate(cx + x_off, cy + y_off)
            cr.rotate(3 * math.pi / 2)
            cr.scale(arrow_scale, -arrow_scale)

        # Center the SVG arrow artwork around its local bounding box.
        cr.translate(-45, -37)

        self._espool_arrow_path(cr)

        cr.set_source_rgba(0.50, 0.50, 0.50, 0.70)
        cr.fill_preserve()

        cr.set_source_rgba(0.80, 0.80, 0.80, 0.45)
        cr.set_line_width(3.0)
        cr.stroke()

        cr.restore()

    def _espool_arrow_path(self, cr):
        cr.move_to(89.561, 35.5)
        cr.line_to(60.333, 15.734)
        cr.curve_to(60.025, 15.526, 59.629, 15.505, 59.304, 15.679)
        cr.curve_to(58.977, 15.852, 58.773, 16.192, 58.773, 16.562)
        cr.line_to(58.773, 24.549)
        cr.curve_to(46.735, 24.811, 32.467, 29.750, 21.272, 37.572)
        cr.curve_to(7.554, 47.155, 0, 59.894, 0, 73.438)
        cr.curve_to(0, 73.909, 0.329, 74.316, 0.790, 74.416)
        cr.curve_to(0.860, 74.432, 0.931, 74.438, 1.000, 74.438)
        cr.curve_to(1.386, 74.438, 1.747, 74.213, 1.911, 73.850)
        cr.curve_to(9.734, 56.538, 28.863, 47.667, 58.772, 47.474)
        cr.line_to(58.772, 56.094)
        cr.curve_to(58.772, 56.464, 58.976, 56.804, 59.303, 56.977)
        cr.curve_to(59.628, 57.150, 60.025, 57.130, 60.332, 56.922)
        cr.line_to(89.560, 37.156)
        cr.curve_to(89.835, 36.971, 90.000, 36.661, 90.000, 36.329)
        cr.curve_to(90.000, 35.997, 89.835, 35.686, 89.561, 35.500)
        cr.close_path()

    # ---------------------------------------------------------------------------
    # Draw gate status / filament availability and number
    # ---------------------------------------------------------------------------

    def _draw_gate_status(self, cr, item, cx, tray_top, tray_h, slot_w, spool_h):
        badge_w = min(slot_w * 0.72, spool_h * 0.42)

        # Less tall than before.
        badge_h = min(tray_h * 0.30, spool_h * 0.13)

        # Sit a little lower than before.
        badge_y = tray_top + tray_h * 0.48
        badge_x = cx - badge_w / 2
        radius = badge_h * 0.22

        selected_fill = (0.30, 1.00, 0.10)
        transparent_fill = (0, 0, 0, 0)

        if item["gate"] == TOOL_GATE_BYPASS:
            badge_label = "Byp"
            tool_label = ""
            fill_rgba = (*selected_fill, 1.0) if item["selected"] else transparent_fill
            stroke_rgb = None
        else:
            badge_label = str(item["gate"])
            tool_label = self._panel.get_tools_for_gate_str(item["gate"])
            fill_rgba = (*selected_fill, 1.0) if item["selected"] else transparent_fill

            if item["status"] in (GATE_AVAILABLE, GATE_AVAILABLE_FROM_BUFFER):
                stroke_rgb = (0.20, 0.85, 0.20)
            elif item["status"] == GATE_EMPTY:
                stroke_rgb = (0.55, 0.55, 0.55)
            else:
                stroke_rgb = (1.00, 0.55, 0.05)

        style = self.get_style_context()
        fg = style.get_color(Gtk.StateFlags.NORMAL)

        # Tool text above badge, e.g. T0, T11, T3+
        if tool_label:
            cr.save()
            cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)
            tool_font_size = max(7, min(spool_h * 0.105, slot_w * 0.34))
            cr.set_font_size(tool_font_size)
            xb, yb, tw, th, xa, ya = cr.text_extents(tool_label)

            badge_gap = spool_h * 0.045  # Space between tool text and badge
            tool_y = badge_y - th - badge_gap
            cr.set_source_rgba(fg.red, fg.green, fg.blue, fg.alpha)
            cr.move_to(cx - tw / 2 - xb, tool_y - yb)
            cr.show_text(tool_label)
            cr.restore()

        self._draw_rounded_rect(
            cr,
            badge_x,
            badge_y,
            badge_w,
            badge_h,
            radius,
            fill_rgb=fill_rgba,
            stroke_rgb=stroke_rgb,
            stroke_width=2,
        )

        cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        font_size = max(7, min(badge_h * 0.62, spool_h * 0.09))
        cr.set_font_size(font_size)

        xb, yb, tw, th, xa, ya = cr.text_extents(badge_label)

        if item["selected"]:
            cr.set_source_rgb(0.0, 0.0, 0.0)
        else:
            cr.set_source_rgba(fg.red, fg.green, fg.blue, fg.alpha)

        cr.move_to(
            cx - tw / 2 - xb,
            badge_y + badge_h / 2 - th / 2 - yb,
        )
        cr.show_text(badge_label)

    # ---------------------------------------------------------------------------
    # Draw spool tray clipping lower part of spool
    # ---------------------------------------------------------------------------

    def _draw_tray(self, cr, x, y, w, h):
        tray_grad = cairo.LinearGradient(0, y, 0, y + h)
        tray_grad.add_color_stop_rgb(0.0, 0.34, 0.35, 0.36)  # mid grey top
        tray_grad.add_color_stop_rgb(1.0, 0.06, 0.07, 0.08)  # very dark bottom

        self._draw_rounded_rect(
            cr,
            x,
            y,
            w,
            h,
            7,
            fill_rgb=tray_grad,
            stroke_rgb=(0.18, 0.19, 0.20),
            stroke_width=1.0,
        )

        # Bright top highlight / lip
        cr.save()
        cr.set_source_rgba(1, 1, 1, 0.32)
        cr.set_line_width(1.0)
        cr.move_to(x + 7, y + 1.5)
        cr.line_to(x + w - 7, y + 1.5)
        cr.stroke()
        cr.restore()

        # Soft darker line just under the lip
        cr.save()
        cr.set_source_rgba(0, 0, 0, 0.30)
        cr.set_line_width(1.0)
        cr.move_to(x + 7, y + 3.0)
        cr.line_to(x + w - 7, y + 3.0)
        cr.stroke()
        cr.restore()

    def _draw_unit_lid(self, cr, x, y, w, h, spool_h):
        radius = spool_h * 0.10

        # Main glass tint.
        glass_grad = cairo.LinearGradient(0, y, 0, y + h)
        glass_grad.add_color_stop_rgba(0.00, 1.00, 1.00, 1.00, 0.10)
        glass_grad.add_color_stop_rgba(0.25, 0.80, 0.90, 1.00, 0.04)
        glass_grad.add_color_stop_rgba(1.00, 0.20, 0.24, 0.28, 0.05)

        self._draw_rounded_rect(
            cr,
            x,
            y,
            w,
            h,
            radius,
            fill_rgb=glass_grad,
            stroke_rgb=(1.0, 1.0, 1.0, 0.14),
            stroke_width=max(1.0, spool_h * 0.012),
        )

        # Top glossy reflection band.
        highlight_h = spool_h * 0.16
        highlight_grad = cairo.LinearGradient(0, y, 0, y + highlight_h)
        highlight_grad.add_color_stop_rgba(0.00, 1.0, 1.0, 1.0, 0.18)
        highlight_grad.add_color_stop_rgba(1.00, 1.0, 1.0, 1.0, 0.00)

        cr.save()
        self._rounded_rect_path(cr, x + 1, y + 1, w - 2, highlight_h, radius * 0.75)
        cr.clip()
        cr.set_source(highlight_grad)
        cr.paint()
        cr.restore()

    def scroll_gate_into_view(self, gate, center=False):
        if self._items is None:
            self._items = self._build_items()

        alloc = self.get_allocation()
        width = alloc.width
        height = alloc.height

        if width <= 1 or height <= 1:
            self._pending_gate_scroll = (gate, center)
            return

        self._pending_gate_scroll = None

        groups = self._items
        total_spools = sum(len(g) for g in groups)
        if total_spools == 0:
            return

        layout = self._get_layout(width, height)

        slot_w = layout["slot_w"]
        group_gap = layout["group_gap"]
        margin = layout["margin"]
        scroll_pad = layout["scroll_pad"]
        tray_pad = slot_w * layout["tray_pad_ratio"]

        viewport_w = width - margin * 2

        content_w = (
            total_spools * slot_w
            + max(0, len(groups) - 1) * (group_gap + 2 * tray_pad)  # CHANGED
            + scroll_pad * 2
        )

        max_scroll_x = max(0, content_w - viewport_w)

        ordered_items = []
        x = margin + scroll_pad

        for group in groups:
            for item in group:
                ordered_items.append((item, x))
                x += slot_w

            x += group_gap + 2 * tray_pad

        first_gate = ordered_items[0][0]["gate"]
        last_gate = ordered_items[-1][0]["gate"]

        if gate == first_gate:
            target_scroll_x = 0

        elif gate == last_gate:
            target_scroll_x = max_scroll_x

        else:
            target_scroll_x = None

            for item, slot_x in ordered_items:
                if item["gate"] != gate:
                    continue

                slot_right = slot_x + slot_w
                slot_center = slot_x + slot_w / 2

                visible_left = margin + self._scroll_x
                visible_right = visible_left + viewport_w

                fully_visible = slot_x >= visible_left and slot_right <= visible_right

                if fully_visible and not center:
                    return

                if center:
                    target_scroll_x = slot_center - viewport_w / 2 - margin
                else:
                    if slot_x < visible_left:
                        target_scroll_x = slot_x - margin
                    elif slot_right > visible_right:
                        target_scroll_x = slot_right - margin - viewport_w
                    else:
                        target_scroll_x = self._scroll_x

                break

            if target_scroll_x is None:
                return

        new_scroll_x = max(0, min(target_scroll_x, max_scroll_x))

        if new_scroll_x != self._scroll_x:
            self._scroll_x = new_scroll_x
            self.queue_draw()

    def _on_size_allocate(self, widget, allocation):
        if self._pending_gate_scroll is None or allocation.width <= 1 or allocation.height <= 1:
            return

        gate, center = self._pending_gate_scroll
        self._pending_gate_scroll = None
        self.scroll_gate_into_view(gate, center)

    def _invalidate_render_cache(self):
        self._render_cache = None
        self._render_cache_key = None

    # ---------------------------------------------------------------------------
    # Scrolling and Pop-up action handling
    # ---------------------------------------------------------------------------

    def _hit_test_spool(self, px, py):
        # Hitboxes are stored left-to-right, which matches the visual topmost
        # order when spools are drawn right-to-left.
        for gate, x, y, w, h in self._hitboxes:
            if x <= px <= x + w and y <= py <= y + h:
                return gate
        return None

    def _on_button_press(self, widget, event):
        if event.button != 1:
            return False

        self._drag_active = True
        self._drag_start_x = event.x
        self._drag_start_y = event.y
        self._drag_start_scroll_x = self._scroll_x
        return True

    def _on_motion(self, widget, event):
        if not self._drag_active:
            return False

        dx = event.x - self._drag_start_x
        dy = event.y - self._drag_start_y

        moved = abs(dx) > 8 or abs(dy) > 8
        if not moved:
            return True

        new_scroll_x = self._drag_start_scroll_x - dx
        if new_scroll_x != self._scroll_x:
            self._scroll_x = new_scroll_x
            self.queue_draw()

        return True

    def _on_button_release(self, widget, event):
        if not self._drag_active:
            return False

        self._drag_active = False

        dx = event.x - self._drag_start_x
        dy = event.y - self._drag_start_y
        moved = abs(dx) > 8 or abs(dy) > 8

        if not moved:
            gate = self._hit_test_spool(event.x, event.y)
            if gate is not None:
                self._show_gate_popover(gate, event.x, event.y)

        return True

    def _on_scroll(self, widget, event):
        step = self.get_allocation().height * 0.45

        if event.direction == Gdk.ScrollDirection.LEFT:
            self._scroll_x -= step
        elif event.direction == Gdk.ScrollDirection.RIGHT:
            self._scroll_x += step
        elif event.direction == Gdk.ScrollDirection.UP:
            self._scroll_x -= step
        elif event.direction == Gdk.ScrollDirection.DOWN:
            self._scroll_x += step
        else:
            return False

        self.queue_draw()
        return True

    def _show_gate_popover(self, gate, x, y):
        if self._popover_timeout_id is not None:
            GLib.source_remove(self._popover_timeout_id)
            self._popover_timeout_id = None

        mmu = self._printer.get_stat("mmu")
        print_state = mmu.get("print_state")
        if print_state == "printing":
            return

        self._popover_gate = gate

        rect = Gdk.Rectangle()
        rect.x = int(x)
        rect.y = int(y)
        rect.width = 1
        rect.height = 1
        self._popover.set_pointing_to(rect)

        self._popover_title.set_text(f"Gate {gate}" if gate != TOOL_GATE_BYPASS else "Bypass")
        self._update_popover_button_sensitivity(gate)
        self._popover.show_all()
        self._popover.popup()
        self._popover_timeout_id = GLib.timeout_add_seconds(3, self._on_popover_timeout)

    def _close_gate_popover(self):
        if self._popover_timeout_id is not None:
            GLib.source_remove(self._popover_timeout_id)
            self._popover_timeout_id = None

        if self._popover is not None:
            self._popover.popdown()

    def _on_popover_show(self, popover):
        self._panel._screen.show_popup_dimmer()

    def _on_popover_closed(self, popover):
        if self._popover_timeout_id is not None:
            GLib.source_remove(self._popover_timeout_id)
            self._popover_timeout_id = None

        self._panel._screen.hide_popup_dimmer()

    def _on_popover_timeout(self):
        self._popover_timeout_id = None
        self._close_gate_popover()
        return False

    def _on_gate_menu_clicked(self, button, action):
        gate = self._popover_gate
        if gate is None:
            return

        self._handle_gate_action(gate, action)
        self._popover.popdown()

    def _update_popover_button_sensitivity(self, gate):
        mmu = self._printer.get_stat("mmu")
        lbl = self._panel.labels

        # We should only get here if not printing
        loaded = mmu["filament"] == "Loaded"
        unloaded = mmu["filament"] == "Unloaded"
        selected = mmu["gate"] == gate
        bypass = gate == TOOL_GATE_BYPASS
        unit = self._panel.get_mmu_unit(gate)
        can_crossload = False
        if unit is not None:
            can_crossload = unit.get("can_crossload", False)

        lbl["menu_select"].set_sensitive(unloaded and not selected)
        lbl["menu_check"].set_sensitive(unloaded and not bypass)
        lbl["menu_preload"].set_sensitive(
            (unloaded or can_crossload and not selected) and not bypass
        )
        lbl["menu_load"].set_sensitive(unloaded and selected)
        lbl["menu_unload"].set_sensitive(loaded and selected)
        lbl["menu_eject"].set_sensitive((unloaded or can_crossload and not selected) and not bypass)

    def _handle_gate_action(self, gate, action):
        self._close_gate_popover()
        api = self._panel._screen._ws.api

        if action == "select":
            if gate == TOOL_GATE_BYPASS:
                api.gcode_script("MMU_SELECT BYPASS=1 QUIET=1")
            else:
                api.gcode_script(f"MMU_SELECT GATE={gate} QUIET=1")
            return

        if action == "preload":
            api.gcode_script(f"MMU_PRELOAD GATE={gate}")
            return

        if action == "load":
            if gate == TOOL_GATE_BYPASS:
                api.gcode_script("MMU_LOAD EXTRUDER_ONLY=1")
            else:
                api.gcode_script("MMU_LOAD")
            return

        if action == "unload":
            if gate == TOOL_GATE_BYPASS:
                api.gcode_script("MMU_UNLOAD EXTRUDER_ONLY=1")
            else:
                api.gcode_script("MMU_UNLOAD")
            return

        if action == "eject":
            api.gcode_script(f"MMU_EJECT GATE={gate}")
            return

        if action == "check":
            api.gcode_script(f"MMU_CHECK_GATE GATE={gate}")
            return

        # Shouldn't get here
        logging.error(f"MMU: Illegal action {action} on gate {gate}")

    # ---------------------------------------------------------------------------
    # Drawing helpers
    # ---------------------------------------------------------------------------

    def _get_layout(self, width, height):
        """
        Centralized layout sizing logic for tweaking look and feel of major components
        """
        top_margin = height * 0.04  # Top padding
        bottom_margin = height * 0.01  # Bottom padding

        spool_aspect = 0.77  # Overall spool width/height ratio
        slot_overlap = 0.47  # Spool centre spacing

        content_h = height - top_margin - bottom_margin

        spool_h = (
            content_h * 0.86
        )  # Height drives spool size. Everything else is derived from spool_h
        spool_w = spool_h * spool_aspect  # Overall drawing width allocated to one spool image
        slot_w = (
            spool_w * slot_overlap
        )  # Horizontal spacing between spool centers; Smaller = tighter overlap inside a unit.

        margin = spool_w * 0.1  # Left/right outer margin
        scroll_pad = slot_w * 0.10  # Extra scroll padding before first and after last spool

        tray_pad_ratio = 0.25
        group_gap = spool_w * 0.10  # Gap between separate MMU units, in spool-height units

        spool_cy = top_margin + content_h * 0.44

        # Tray anchored to spool position.
        tray_top = spool_cy + spool_h * 0.24
        tray_h = height - bottom_margin - tray_top

        return {
            "spool_h": spool_h,
            "spool_w": spool_w,
            "tray_pad_ratio": tray_pad_ratio,
            "group_gap": group_gap,
            "margin": margin,
            "slot_w": slot_w,
            "top_margin": top_margin,
            "bottom_margin": bottom_margin,
            "scroll_pad": scroll_pad,
            "spool_cy": spool_cy,
            "tray_top": tray_top,
            "tray_h": tray_h,
        }

    def _draw_oval(self, cr, cx, cy, w, h, fill_rgb, stroke_rgb=None, stroke_width=1.0):
        cr.save()
        cr.translate(cx, cy)
        cr.scale(w / 2, h / 2)
        cr.arc(0, 0, 1, 0, math.tau)
        cr.restore()

        if len(fill_rgb) == 4:
            cr.set_source_rgba(*fill_rgb)
        else:
            cr.set_source_rgb(*fill_rgb)

        cr.fill_preserve()

        if stroke_rgb is not None:
            cr.set_line_width(stroke_width)

            if len(stroke_rgb) == 4:
                cr.set_source_rgba(*stroke_rgb)
            else:
                cr.set_source_rgb(*stroke_rgb)
            cr.stroke()
        else:
            cr.new_path()

    def _draw_rounded_rect(
        self, cr, x, y, w, h, r, fill_rgb=None, stroke_rgb=None, stroke_width=1.0
    ):
        cr.new_sub_path()
        cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
        cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
        cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
        cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
        cr.close_path()

        if fill_rgb is not None:
            if isinstance(fill_rgb, cairo.Pattern):
                cr.set_source(fill_rgb)
            elif len(fill_rgb) == 4:
                cr.set_source_rgba(*fill_rgb)
            else:
                cr.set_source_rgb(*fill_rgb)

            if stroke_rgb is not None:
                cr.fill_preserve()
            else:
                cr.fill()

        if stroke_rgb is not None:
            cr.set_line_width(stroke_width)

            if isinstance(stroke_rgb, cairo.Pattern):
                cr.set_source(stroke_rgb)
            elif len(stroke_rgb) == 4:
                cr.set_source_rgba(*stroke_rgb)
            else:
                cr.set_source_rgb(*stroke_rgb)

            cr.stroke()

    def _rounded_rect_path(self, cr, x, y, w, h, r):
        cr.new_sub_path()
        cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
        cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
        cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
        cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
        cr.close_path()


# ---------------------------------------------------------------------------
# SPOOL/FILAMENT DETAILS WIDGET
# ---------------------------------------------------------------------------


class MmuSpoolDetails(Gtk.Box):
    def __init__(self, printer, panel):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self._printer = printer
        self._panel = panel
        self._gate = None

        self.set_hexpand(True)
        self.set_vexpand(False)
        self.set_margin_start(2)
        self.set_margin_end(0)
        self.set_margin_top(6)
        self.set_margin_bottom(6)

        self._line1 = self._make_label(["mmu-spool-detail-small", "mmu-spool-detail-margin"])
        self._line2 = self._make_label(["mmu-spool-detail-important"], wrap=True)
        self._line3 = self._make_label(["mmu-spool-detail-normal"])
        self._line4 = self._make_label(
            ["mmu-spool-detail-small", "mmu-spool-detail-margin"], wrap=self._panel.show_spool_tray
        )
        self._line5 = self._make_label(["mmu-spool-detail-small", "mmu-spool-detail-margin"])

        self._header_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self._header_box.set_margin_start(4)
        self._header_box.set_margin_end(4)
        self._header_box.set_margin_top(4)
        self._header_box.set_margin_bottom(4)

        self._header_box.pack_start(self._line2, False, False, 0)
        self._header_box.pack_start(self._line3, False, False, 0)

        self._header_eventbox = Gtk.EventBox()
        self._header_eventbox.set_hexpand(True)
        self._header_eventbox.set_halign(Gtk.Align.FILL)
        self._header_eventbox.get_style_context().add_class("mmu-spool-detail-header")
        self._header_eventbox.add(self._header_box)

        self.pack_start(self._line1, False, False, 0)
        self.pack_start(self._header_eventbox, False, False, 0)
        self.pack_start(self._line4, False, False, 0)
        self.pack_start(self._line5, False, False, 0)

        self.set_gate(None)

    def _make_label(self, css_classes, wrap=False):
        label = Gtk.Label()

        label.set_xalign(0.0)
        label.set_yalign(0.5)
        label.set_hexpand(True)

        if wrap:
            label.set_line_wrap(True)
            label.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
            label.set_lines(2)
            label.set_max_width_chars(1)  # use allocated width
            label.set_justify(Gtk.Justification.LEFT)
        else:
            label.set_single_line_mode(True)
            label.set_ellipsize(Pango.EllipsizeMode.END)
            label.set_lines(1)

        label.get_style_context().add_class("mmu-spool-detail")
        for css in css_classes:
            label.get_style_context().add_class(css)

        return label

    def set_gate(self, gate):
        self._gate = gate
        self.refresh()

    def refresh(self):
        if self._gate is None or self._gate == TOOL_GATE_BYPASS:
            self._set_lines(
                "Bypass",
                "No spool selected",
                "",
                "",
                "",
            )
            return

        details = self._build_spool_details(self._gate)

        self._set_lines(
            details["line1"],
            details["line2"],
            details["line3"],
            details["line4"],
            details["line5"],
        )

    def _set_lines(self, line1, line2, line3, line4, line5):
        self._line1.set_text(line1 or "")
        self._line2.set_text(line2 or "")
        self._line3.set_text(line3 or "")
        self._line4.set_text(line4 or "")
        self._line5.set_text(line5 or "")

    def _build_spool_details(self, gate):
        mmu = self._printer.get_stat("mmu") or {}

        filament_name = self._get_gate_value(mmu, "gate_filament_name", gate, "Unknown")
        material = self._get_gate_value(mmu, "gate_material", gate, "?")
        temperature = self._get_gate_value(mmu, "gate_temperature", gate, None)
        speed = self._get_gate_value(mmu, "gate_speed_override", gate, 100)
        spool_id = self._get_gate_value(mmu, "gate_spool_id", gate, -1)

        # Get Spoolman supplied details
        spool = self._panel.spools.get(str(spool_id))
        filament = getattr(spool, "filament", None)

        vendor = (
            filament.vendor.name
            if filament and getattr(filament, "vendor", None)
            else "Unknown vendor"
        )

        description = getattr(filament, "name", None) or filament_name or "Unknown"

        remaining_weight = getattr(spool, "remaining_weight", None)
        total_weight = getattr(spool, "initial_weight", None) or getattr(filament, "weight", None)
        remaining_length = getattr(spool, "remaining_length", None)

        line1 = f"{vendor}"
        line2 = description

        line3_parts = []
        if material:
            line3_parts.append(str(material))
        if temperature is not None:
            line3_parts.append(f"{temperature}°C")

        try:
            speed_value = int(speed)
        except (TypeError, ValueError):
            speed_value = 100

        if speed_value != 100:
            line3_parts.append(f"Speed: {speed}%")

        line3 = " | ".join(line3_parts)

        try:
            spool_id_value = int(spool_id)
        except (TypeError, ValueError):
            spool_id_value = -1

        if spool_id is None or spool_id_value < 0:
            line4 = "No spool ID"
        else:
            line4_parts = [f"ID #{spool_id}"] if self._panel.show_spool_tray else []

            if remaining_weight is not None and total_weight is not None:
                line4_parts.append(
                    f"{self._format_weight(remaining_weight)} / {self._format_weight(total_weight)}"
                )

            if remaining_length is not None:
                line4_parts.append(f"{self._format_length(remaining_length)}")

            line4 = " | ".join(line4_parts)

        es_gates = self._panel.get_endless_spool_group_order(gate)
        line5 = f"∞:{'>'.join(str(g) for g in es_gates)}" if es_gates else ""

        return {
            "line1": line1,
            "line2": line2,
            "line3": line3,
            "line4": line4,
            "line5": line5,
        }

    def _get_gate_value(self, mmu, key, gate, default=None):
        values = mmu.get(key)
        if isinstance(values, (list, tuple)) and 0 <= gate < len(values):
            return values[gate]
        return default

    def _format_weight(self, grams):
        try:
            grams = float(grams)
        except (TypeError, ValueError):
            return str(grams)

        if grams >= 1000 and grams % 1000 == 0:
            return f"{int(grams / 1000)}kg"
        if grams >= 1000:
            return f"{grams / 1000:.1f}kg"
        return f"{int(round(grams))}g"

    def _format_length(self, meters):
        try:
            meters = float(meters)
        except (TypeError, ValueError):
            return str(meters)

        return f"{int(round(meters))}m"
