"""
py2Dmol/viewer.py
-----------------
AI Context: MAIN PYTHON INTERFACE
- Defines the `view` class, the primary entry point for Python users.
- Manages the internal list of objects and frames.
- Handles serialization of data to JSON for the frontend.
- Generates HTML/JS for embedding in Jupyter/Colab.
- Implements the "Live Mode" communication bridge (Python -> JS).
"""
import base64
import json
import copy
import math
import numbers
import operator
import numpy as np
import re
from typing import Optional, Dict, Any
from IPython.display import display, HTML, Javascript, update_display
    
# ============================================================================
# BROADCAST OPERATION CONSTANTS
# ============================================================================

# Operation names for BroadcastChannel messages (Python -> JavaScript)
OP_INCREMENTAL_UPDATE = "incrementalStateUpdate"
OP_REPLACE_FRAME = "replaceFrame"

# ============================================================================
# CONFIG DEFAULTS - Single source of truth
# ============================================================================

DEFAULT_CONFIG = {
    "display": {
        "size": [400, 400],
        "rotate": False,
        "autoplay": False,
        "controls": True,
        "box": True,
        "background": "white"
    },
    "rendering": {
        "style": "tube",
        "thickness": 0,
        "sheet_flat": 0.0,
        "arrows": True,
        "pencil": 0.0,
        "detail": 4,
        "fade": 0,
        "smooth": True,
        "highlight": 1.8,
        "outline_tint": 0.0,
        "shadow": True,
        "shade": 1.0,
        "shadow_strength": 0.5,
        "outline": "full",
        "width": 3.0,
        "ortho": 0.5,
        "cyclic": True,
        # WHICH PAINTER, BY PICKING THE BUNDLE. A bundle carries exactly one,
        # and the renderer works out which from what is loaded - so this is not
        # a runtime switch, it chooses the file inlined into the cell. True
        # writes the WebGL2 one, False the 2D one, which is 46 KB smaller,
        # needs no WebGL2 and is the only one that can save an SVG.
        "gpu": True,
    },
    "color": {
        "mode": "auto",
        "colorblind": False
    },
    # The residue x residue heatmap panel. It draws the PAE and whatever
    # else a frame's `maps` carries; `pae=True` is the same switch under its
    # old name, and normalizeConfig in core/mol.js accepts either.
    "heatmap": {
        "enabled": False,
        "size": 300
    },
    # The confidence trace, one column per residue of the drawn frame. Off by
    # default like the heatmap: it adds a tab, which is a layout change.
    "plddt": {
        "enabled": False,
        "size": 300
    },
    "scatter": {
        "enabled": False,
        "size": 300
    },
    "overlay": {
        "enabled": False
    },
    # THE SELECTION PANEL, AND THE CLICK THAT FILLS IT - one key, off by
    # default. Both used to be the website's alone, because the panel was two
    # hundred lines of markup in index.html; parts/panel.js builds it for every
    # shell now, so a notebook can have it. Off unless asked, because turning
    # it on changes what a click DOES in every existing notebook.
    "selection": {
        "enabled": False
    },
    "cutoffs": {
        "protein_bond": 5.0,
        "nucleic_bond": 7.5,
        # 🔴 None, NOT 2.0 - "the renderer decides", which since src/io/bonds.js
        # means the element table. A default written out here is a value the
        # renderer cannot tell from a caller's choice, and it read it as one:
        # the flat 2.0 A won on every notebook, which is the exact path the
        # table was added for. A number here still means that number and
        # nothing else.
        "ligand_bond": None
    }
}


# config["rendering"] key  ->  viewer_state key, the web app's names for the
# same settings. ONE table, read in both directions: save_state writes
# viewer_state from it and load_state reads viewer_state back through it, and
# two copies would eventually disagree about a key and drop a setting in one
# direction only.
_RENDER_STATE_KEYS = (
    ("style", "style"),
    ("preset", "preset"),
    ("thickness", "thickness"),
    ("detail", "detail"),
    ("smooth", "smooth"),
    ("arrows", "arrows"),
    ("sheet_flat", "sheet_flat"),
    ("pencil", "pencil"),
    ("highlight", "highlight"),
    ("outline_tint", "outline_tint"),
    ("outline", "outline_mode"),
    ("width", "line_width"),
    ("shade", "shade"),
    ("shadow", "shadow_enabled"),
    ("ortho", "ortho_slider_value"),
)


def _nest_config(**flat):
    """Convert flat kwargs to nested config."""
    config = json.loads(json.dumps(DEFAULT_CONFIG))  # Deep copy
    
    # Display
    if "size" in flat: config["display"]["size"] = flat["size"]
    if "rotate" in flat: config["display"]["rotate"] = flat["rotate"]
    if "autoplay" in flat: config["display"]["autoplay"] = flat["autoplay"]
    if "controls" in flat: config["display"]["controls"] = flat["controls"]
    if "box" in flat: config["display"]["box"] = flat["box"]
    if "bg" in flat: config["display"]["background"] = flat["bg"]
    
    # Rendering
    if "style" in flat: config["rendering"]["style"] = flat["style"]
    if "thickness" in flat: config["rendering"]["thickness"] = flat["thickness"]
    if "sheet_flat" in flat: config["rendering"]["sheet_flat"] = flat["sheet_flat"]
    if "arrows" in flat: config["rendering"]["arrows"] = flat["arrows"]
    if "pencil" in flat: config["rendering"]["pencil"] = flat["pencil"]
    if "detail" in flat: config["rendering"]["detail"] = flat["detail"]
    if "fade" in flat: config["rendering"]["fade"] = flat["fade"]
    if flat.get("smooth") is not None: config["rendering"]["smooth"] = flat["smooth"]
    if "highlight" in flat: config["rendering"]["highlight"] = flat["highlight"]
    if "outline_tint" in flat: config["rendering"]["outline_tint"] = flat["outline_tint"]
    if "shadow" in flat: config["rendering"]["shadow"] = flat["shadow"]
    if flat.get("shade") is not None: config["rendering"]["shade"] = flat["shade"]
    if "shadow_strength" in flat: config["rendering"]["shadow_strength"] = flat["shadow_strength"]
    if "outline" in flat: config["rendering"]["outline"] = flat["outline"]
    if "width" in flat: config["rendering"]["width"] = flat["width"]
    if "ortho" in flat: config["rendering"]["ortho"] = flat["ortho"]
    if "gpu" in flat: config["rendering"]["gpu"] = flat["gpu"]
    if "cyclic" in flat: config["rendering"]["cyclic"] = flat["cyclic"]
    # None = leave the key out so the renderer's default (plates on) applies
    if flat.get("base_plates") is not None:
        config["rendering"]["base_plates"] = flat["base_plates"]
    # named cartoon preset (GUI dropdown label; the VALUES travel as the
    # concrete settings above)
    if flat.get("preset") is not None:
        config["rendering"]["preset"] = flat["preset"]

    # Color
    if "color" in flat: config["color"]["mode"] = flat["color"]
    if "colorblind" in flat: config["color"]["colorblind"] = flat["colorblind"]
    # None = leave the key out so the renderer's default palette applies
    if flat.get("ss_palette") is not None:
        config["color"]["ss_palette"] = flat["ss_palette"]
    
    # The heatmap panel, under either name. `pae=` came first and is what
    # every notebook that exists passes, so it is accepted and NOT warned
    # about - a rename whose old spelling still works is the whole point.
    if "pae" in flat: config["heatmap"]["enabled"] = flat["pae"]
    if "pae_size" in flat: config["heatmap"]["size"] = flat["pae_size"]
    if flat.get("heatmap") is not None:
        config["heatmap"]["enabled"] = flat["heatmap"]
    if flat.get("heatmap_size") is not None:
        config["heatmap"]["size"] = flat["heatmap_size"]
    if flat.get("plddt") is not None:
        config["plddt"]["enabled"] = flat["plddt"]
    if flat.get("plddt_size") is not None:
        config["plddt"]["size"] = flat["plddt_size"]

    # Scatter
    if "scatter" in flat:
        if isinstance(flat["scatter"], dict):
            config["scatter"] = {
                "enabled": flat["scatter"].get("enabled", True),
                "size": flat["scatter"].get("size", 300)
            }
        elif flat["scatter"] is True:
            config["scatter"]["enabled"] = True
        elif flat["scatter"] is False:
            config["scatter"]["enabled"] = False
    if "scatter_size" in flat: config["scatter"]["size"] = flat["scatter_size"]

    # Overlay
    if "overlay" in flat: config["overlay"]["enabled"] = flat["overlay"]

    # Selection: the panel and the click, one key
    if "selection" in flat: config["selection"]["enabled"] = flat["selection"]

    # ...AND SEVERAL OBJECTS, which is a different question. Carried as a plain
    # top-level flag and resolved to a list of names in _display_viewer, where
    # the objects it would name actually exist.
    if flat.get("multi"): config["multi"] = True

    # Cutoffs
    if "cutoffs" in flat and isinstance(flat["cutoffs"], dict):
        for key in ("protein_bond", "nucleic_bond", "ligand_bond"):
            if key in flat["cutoffs"]:
                config["cutoffs"][key] = float(flat["cutoffs"][key])

    return config
    
import importlib.resources
from . import resources as py2dmol_resources

def _resource_text(relpath):
    """One shipped resource, by its path under py2Dmol/resources/.

    The flat, deprecated reader could only see the top of the package, and the
    resources live in core/, parts/, cartoon/ and panels/ now - so every read
    goes through files() and a relative path. tools/bundle.py and
    tests/packaging.py both scan for these calls to check that what the notebook
    inlines is what setup.py ships.
    """
    return importlib.resources.files(py2dmol_resources).joinpath(relpath).read_text()

import gemmi
import uuid
import os
import urllib.request


# --- PLUGINS (docs/PLUGINS.md) ---------------------------------------------
#
# A plugin is JavaScript that draws things that are not residues, and a payload
# Python hands it. The payload lives on the VIEWER (view._plugins), never on an
# object: save_state writes objects through a whitelist, so a per-object key is
# dropped on the way out - tests/plugin_state.py keeps that as a control.
#
# TRUST. A plugin's source is INLINE SCRIPT in the HTML the reader opens, which
# is exactly what the core is. There is no sandbox and no sandbox is promised:
# open a page with a plugin only as you would open one with any other script.

# Plugins that ship inside py2Dmol itself, so load_state does not call their
# payloads "unknown". None yet.
_BUILTIN_PLUGINS = frozenset()

# name -> (JavaScript source, version), for plugins registered in THIS process.
_PLUGIN_SOURCES = {}

_PLUGIN_NAME = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.\-]{0,63}$')


def _check_plugin_name(name):
    if not isinstance(name, str) or not _PLUGIN_NAME.match(name):
        raise ValueError(
            "plugin name %r: use letters, digits, '.', '_' or '-' (at most 64,"
            " starting with a letter or digit) - it becomes an HTML attribute"
            " and a key in the state file" % (name,))
    return name


def register_plugin(name, js_source, version=None):
    """Register an external plugin's JavaScript, to be inlined into every page
    whose viewer carries a payload for ``name`` (see ``view.add_plugin``).

    The source must register itself with ``window.py2dmolPlugins``, in a way
    that works whether it runs before or after the viewer library (the
    notebook loads them in either order)::

        (function () {
          var P = window.py2dmolPlugins = window.py2dmolPlugins || {list: [], pending: []};
          var def = {name: "mine", version: "1", apiVersion: 1, prims: function (ctx) { ... }};
          if (P.register) P.register(def); else P.pending.push(def);
        })();

    THE SOURCE IS INLINED INTO A ``<script>`` ELEMENT, so two sequences cannot
    appear in it and are REFUSED with ValueError rather than escaped: escaping
    ``</script`` or ``<!--`` is only safe inside a string, and this function
    cannot know where in your code it is. Write ``"<\\/script>"`` or
    ``"<" + "!--"`` if you need the text.

    Trust model: plugin JavaScript is inline script in an HTML page the reader
    opens, exactly like the core - there is no sandbox.

    Args:
        name (str): the plugin's name; the key payloads are stored under.
        js_source (str): the JavaScript.
        version (str, optional): recorded with the source, for your own use.
    """
    _check_plugin_name(name)
    if not isinstance(js_source, str):
        raise TypeError("register_plugin: js_source must be str, not %s"
                        % type(js_source).__name__)
    low = js_source.lower()
    for bad in ('</script', '<!--'):
        if bad in low:
            raise ValueError(
                "register_plugin(%r): the source contains %r, which would end or"
                " confuse the <script> element it is inlined into. It cannot be"
                " escaped safely without knowing where in the code it is - write"
                " it so it does not appear literally (\"<\\/script>\","
                " \"<\" + \"!--\")." % (name, bad))
    _PLUGIN_SOURCES[name] = (js_source, version)


def _known_plugin_names():
    return set(_PLUGIN_SOURCES) | set(_BUILTIN_PLUGINS)


# NO best_view HERE ANY MORE. It ran an SVD with numpy on every first frame and
# shipped the resulting rotation in the payload, because the JavaScript side had
# no SVD of its own without numeric.js - a CDN script pulled into every page for
# that one routine. src/io/math.js grew svd3, numeric.js went, and the reason went
# with it.
#
# Orienting is now parts/orient.js, run once when the first frame lands, which
# is the same code the website's Orient button uses. One implementation instead
# of two that could drift - and they had already diverged: this one searched a
# fixed set of candidate orientations, and the JavaScript one relaxes toward the
# best.

# NO KABSCH HERE EITHER. It superposed each frame on the one before it before
# the payload was built, and src/io/math.js has had a Kabsch of its own since
# numeric.js was dropped - so this was a second implementation, in numpy, of an
# answer the browser could reach itself.
#
# src/core/mol.js's addFrame does it now, which is also the single funnel every
# frame arrives through: a static payload, a frame streamed into a live cell,
# and an embed calling addFrame directly. What travels from here is the REQUEST
# - align and allow_reflection - rather than the result.
#
# The last thing numpy did for the viewing geometry went with best_view a
# commit earlier. numpy is still needed for the coordinates themselves.

# --- Color System Constants ---

VALID_COLOR_MODES = {"chain", "plddt", "rainbow", "auto", "entropy", "deepmind",
                     "ss", "hydrophobicity"}
"""Valid color modes for protein visualization.

"ss" colours by secondary structure (strands green, helices blue, loops pale
blue) - the convention of the Richardson drawings. It is implemented in
cartoon/geom.js, which owns the SS assignment, and registered there as a
custom colour mode, so it is available to every style."""

# --- Color Utilities ---

def _normalize_color(color):
    """
    Normalize a color input to standard format.

    Args:
        color: Can be:
            - None: No color specified
            - String (mode): "chain", "plddt", "rainbow", "auto", "entropy", "deepmind"
            - String (literal): "red", "#ff0000", etc.
            - Dict (advanced): {
                "chain": {"A": "red", "B": "#ff0000"},  # Chain-level (simplest)
                "position": {0: "blue", 5: "red"},     # Position-level
                "frame": "plddt",                      # Frame-level
                "object": "chain"                      # Object-level
              }

    Returns:
        Normalized color dict or None:
        - If string: {type: "mode"/"literal", value: string}
        - If dict: {type: "advanced", value: dict}
        - If None: None
    """
    if color is None:
        return None

    if isinstance(color, dict):
        # Check if already normalized (has "type" and "value" keys)
        if "type" in color and "value" in color:
            return color

        # Check if it's an advanced format dict (has chain/position/frame/object keys)
        advanced_keys = {"chain", "position", "frame", "object"}
        if any(key in color for key in advanced_keys):
            return {"type": "advanced", "value": color}

        # Otherwise, treat as advanced format anyway
        return {"type": "advanced", "value": color}

    # Handle string format
    color_str = str(color).lower()
    if color_str in VALID_COLOR_MODES:
        return {"type": "mode", "value": color_str}
    else:
        return {"type": "literal", "value": color}

# --- view Class ---

"""
PERSISTENCE & LIVE UPDATE SYSTEM
=================================

The `persistence` parameter controls whether output cells are preserved after notebook reload.

**Quick Summary:**
- persistence=True: add() creates new cells, replace() updates last cell  
- persistence=False: Both update single "mailbox" cell (ephemeral)
- add/replace controls JavaScript frame behavior (append vs replace), independent of persistence

**Implementation:**
- Uses DisplayHandle.update() throughout for safety
- MUST use display_id when calling display() for update() to work

For complete documentation, see: docs/technical_readme.md → "Persistence Modes"
"""

# CRYSTALLISATION ADDITIVES - what a structure carries because of how it was
# GROWN rather than because of what it does: buffers, cryoprotectants,
# precipitants and the counter-ions that come with them.
#
# THE SAME LIST AS CRYSTAL_ADDITIVES IN src/io/parse.js, and it has to stay that
# way - a structure opened in the notebook and the same one dropped on the web
# page must not disagree about what is in it. tests/interaction.js compares the
# two and fails if they drift.
#
# Read the note beside the JS copy for what is deliberately NOT here: PO4, BCT,
# SPM, C8E and every transition metal stay visible, because hiding a real
# cofactor is a worse failure than showing a sulfate.
# ...AND A METAL IS FILTERED BY HOW MANY OF IT THERE ARE, not by what it is.
# One magnesium is an active site; 4UG0's 239 are the mortar a ribosome is
# built with. Counted per residue and only for single-atom ones, so a
# photosystem's 60 chlorophylls are untouched. Same number as CROWD_ION_COUNT
# in src/io/parse.js.
CROWD_ION_COUNT = 20

CRYSTAL_ADDITIVES = {
    # precipitants and cryoprotectants
    'SO4', 'GOL', 'EDO', 'PEG', 'PG4', 'PGE', 'P6G', '1PE', '2PE', 'PE4',
    'MPD', 'MRD', 'BU3', 'IPA', 'DIO', 'DOD', 'TRT', 'P33', 'XPE',
    # buffers
    'TRS', 'MES', 'EPE', 'BTB', 'CIT', 'FLC', 'TLA', 'MLA', 'MLI', 'SIN',
    'CAC', 'BIS', 'PIN', 'HEZ', 'IMD', 'TAR', 'MOH',
    # small anions and organics from the drop
    'ACT', 'ACY', 'FMT', 'OXL', 'NO3', 'AZI', 'CN', 'SCN', 'THJ',
    'DMS', 'DMF', 'ACN', 'EOH', 'MEO', 'URE', 'GAI',
    # reducing agents and thiols
    'BME', 'DTT', 'DTU', 'TCE', 'MTN',
    # counter-ions: the alkali metals and halides that come with the buffer.
    # The transition metals are NOT here.
    'NA', 'K', 'CS', 'RB', 'LI', 'CL', 'BR', 'IOD', 'F',
}






# LENDING, AS TWO SCRIPTS AND A QUESTION.
#
# Both carry the BUNDLE NAME as a key. gpu=False and a tube-only viewer are
# different libraries, and a borrower handed the wrong one would come up
# missing a painter with nothing to say about why - so a lender answers only
# for the key it holds.
def _lend_js(key):
    """Answer askers, and announce on arrival for anyone who asked too early."""
    k = json.dumps(key)
    return (
        "(function(){var K=" + k + ";window.__py2dmolLibKey=K;"
        "var c=new BroadcastChannel('py2dmol_lib');"
        "c.onmessage=function(e){var d=e.data||{};if(d.key!==K)return;"
        "if(d.op==='need')c.postMessage({op:'lib',key:K,src:window.__py2dmolLib});"
        "else if(d.op==='ping')c.postMessage({op:'have',key:K});};"
        "c.postMessage({op:'have',key:K});}());"
    )


def _borrow_js(key):
    """Ask, take a copy - and then answer for it too.

    A single lender is a single point of failure: clear that one cell's output
    and every other viewer goes dark. A borrower that keeps what it was given
    turns one lender into as many as there are live viewers. It cannot help
    when NO frame has the library; nothing can, which is why this is opt-in.
    """
    k = json.dumps(key)
    return (
        "<script>(function(){var K=" + k + ";"
        "if(typeof initializePy2DmolViewer==='function')return;"
        "var c=new BroadcastChannel('py2dmol_lib');"
        "var take=function(s){if(typeof initializePy2DmolViewer==='function')return;"
        "window.__py2dmolLib=s;window.__py2dmolLibKey=K;(0,eval)(s);};"
        "c.onmessage=function(e){var d=e.data||{};if(d.key!==K)return;"
        "if(d.op==='lib')take(d.src);"
        "else if(d.op==='have'&&!window.__py2dmolLib)c.postMessage({op:'need',key:K});"
        "else if((d.op==='need'||d.op==='ping')&&window.__py2dmolLib)"
        "c.postMessage({op:d.op==='ping'?'have':'lib',key:K,src:window.__py2dmolLib});};"
        "c.postMessage({op:'need',key:K});}());</script>\n"
    )


def _can_ask_the_page():
    """Is there a synchronous way to ask the browser what it has?

    This is the whole of what decides whether the library is shared. Where
    the answer is yes, a stale assumption is caught at the next show() and
    costs nothing; where it is no, the only thing available is what this kernel
    remembers writing, and being wrong about that costs a viewer.
    """
    try:
        from google.colab import output as _colab_output   # noqa: PLC0415
        return callable(getattr(_colab_output, 'eval_js', None))
    except Exception:
        return False


def _lender_on_page(key):
    """Is a live frame able to lend this bundle? None when we cannot ask.

    PYTHON CANNOT KNOW THIS BY ITSELF. _LENT_BUNDLE below records what this
    KERNEL has written, which is a guess at what the PAGE still has: clear the
    lending cell's output and the guess is wrong in the direction that breaks
    every later viewer.

    Colab can ask - eval_js runs in the output frame and returns a value to the
    kernel - so where it exists the guess becomes a question. Jupyter has no
    synchronous equivalent (its JS-to-Python channels are comms, and async), so
    there the flag is still the best available and this returns None.

    Any failure returns None rather than raising: a viewer that cannot ask must
    still display.
    """
    try:
        from google.colab import output as _colab_output   # noqa: PLC0415
    except Exception:
        return None
    js = (
        "(async () => { const K = " + json.dumps(key) + ";"
        " const c = new BroadcastChannel('py2dmol_lib');"
        " const seen = await new Promise((res) => {"
        "   const t = setTimeout(() => res(false), 300);"
        "   c.onmessage = (e) => { const d = e.data || {};"
        "     if (d.key === K && (d.op === 'have' || d.op === 'lib'))"
        "       { clearTimeout(t); res(true); } };"
        "   c.postMessage({op: 'ping', key: K}); });"
        " c.close(); return seen; })()"
    )
    try:
        return bool(_colab_output.eval_js(js, timeout_sec=5))
    except Exception:
        return None


# WHICH LIBRARY THIS KERNEL HAS ALREADY WRITTEN INTO A CELL.
#
# Colab gives every cell output its own iframe, so a script in one is invisible
# to the next and each show() writes the whole ~430 KB again - ten viewers is
# 4.3 MB of .ipynb. The frames are same-origin WITH EACH OTHER, which is what
# BroadcastChannel needs and why the live path works, and cross-origin with the
# notebook page: reading a sibling's DOM through `parent` raises SecurityError
# in Colab, measured. So the library travels over the channel instead, which
# carries all 440,215 bytes in 1 ms there.
#
# Keyed by BUNDLE name, because gpu=False and a tube-only viewer are different
# libraries and a borrower must not be handed the wrong one.
_LENT_BUNDLE = None
# ...AND WHICH CELL EXECUTION WROTE IT. 🔴 RE-RUNNING A CELL REPLACES ITS
# OUTPUT, and if that output was the one carrying the library then the page no
# longer has it - while _LENT_BUNDLE still says this kernel lent it, so the new
# viewer writes a request to borrow from something that is gone. One viewer
# cell, run twice, and the second run is a two-second poll and an error box
# telling the reader to re-run the cell that carries the library. It IS that
# cell, so the advice does not work and nothing but a kernel restart recovers.
#
# Python cannot see an output being cleared, but it can see that it is running
# in the SAME CELL as the lend and in a LATER EXECUTION - which is exactly the
# case where the lend is about to be overwritten. A cell that creates several
# viewers is one execution, so the first still lends and the rest still borrow.
_LENT_WHERE = None
_BUNDLE_KEYS = {}


def _missing_library_js(head):
    """Say it, when the renderer is not there. See view.to_html.

    🔴 A PAGE WITH NO LIBRARY DRAWS ITS CHROME AND NOTHING ELSE, which is the
    worst shape a failure can take: buttons, a play bar, an object menu and an
    empty box, so the reader believes the structure failed rather than the
    page. `onerror` on the <script> is not enough for it either - it fires for
    a 404 and not for a file that loaded and is the wrong thing, and a
    document.write from it lands in a document the parser has moved past.

    So this asks the only question that matters, at the end of the body where
    the answer is settled: is `initializePy2DmolViewer` a function. It runs on
    the inline path too, where it can only ever be silent.
    """
    if not head:
        return ''
    return ("<script>if(typeof initializePy2DmolViewer!=='function'){"
            "document.body.insertAdjacentHTML('afterbegin',"
            + json.dumps(
                '<p style="font:14px/1.6 system-ui,sans-serif;color:#b91c1c;'
                'margin:12px;padding:10px;border:1px solid #fca5a5;'
                'border-radius:8px;background:#fef2f2">'
                '<b>py2Dmol could not load its renderer.</b><br>'
                'This page was exported with <code>bundle=&quot;external&quot;</code> '
                'and the script it names is not reachable. The name carries the '
                'bundle&#39;s content hash, so a rebuilt library is a missing file '
                'rather than a wrong drawing: put that file beside this one, or '
                're-export the page.</p>')
            + ");}</script>\n")


def _cell_identity():
    """(cell id, execution count) of the cell running now, or None.

    Read defensively from the kernel's parent header - JupyterLab puts a
    `cellId` in the message metadata and Colab a `colab.cell_id`. Anything
    unexpected returns None, which leaves the sharing exactly as it was.
    """
    try:
        from IPython import get_ipython                    # noqa: PLC0415
        shell = get_ipython()
        if shell is None:
            return None
        meta = (getattr(shell, 'parent_header', None) or {}).get('metadata') or {}
        cell = meta.get('cellId') or (meta.get('colab') or {}).get('cell_id')
        if not cell:
            return None
        return (cell, getattr(shell, 'execution_count', None))
    except Exception:
        return None


# THE ONE NAME FOR THE NOTEBOOK BUNDLE. _display_viewer had it typed in and
# so did the export path, which is two places for a string that must agree:
# save_html names its external file after a hash of THIS bundle, and a viewer
# inlining a different one would ship a page whose library is not the library
# its name claims.
_EXPORT_BUNDLE = "bundles/py2Dmol.notebook.min.js"


def _html_escape(text):
    """For the <title> only - everything else on the page is JSON or markup."""
    return (str(text).replace('&', '&amp;').replace('<', '&lt;')
            .replace('>', '&gt;'))


def _share_key(bundle):
    """The name the lender and the borrower agree on - PATH PLUS CONTENT.

    🔴 IT USED TO BE THE PATH ALONE, and a borrower took whatever the page had
    under that name. In a notebook that is re-run cell by cell - which is how a
    notebook is used - the lending cell can be holding an OLDER library than
    the cell now asking for one, and a payload written by today's viewer.py is
    then handed to yesterday's renderer. Nothing errors: the viewer draws, and
    whatever the two versions disagree about is silently missing. The PAE went
    base64 and an older renderer had no decoder for it, so the plot came up
    empty on a page where everything else looked right.

    Hashing the bundle costs one read, cached here for the process. A borrower
    whose key is not on the page simply inlines its own copy, which is the
    behaviour that was always there for "nobody is lending".
    """
    key = _BUNDLE_KEYS.get(bundle)
    if key is None:
        import hashlib
        digest = hashlib.sha1(_resource_text(bundle).encode('utf-8')).hexdigest()
        key = bundle + '@' + digest[:12]
        _BUNDLE_KEYS[bundle] = key
    return key


# THE PER-FRAME FIELDS, ONCE. Four places used to enumerate these - this
# module builds the payload and the light frame, parts/ui.js rebuilds it on
# arrival, and core/mol.js hands it to setCoords - and every one of them was a
# hand-written run of `if`s. They disagreed, silently and repeatedly: `align`,
# `allow_reflection` and `position_elements` were each lost
# by one side or the other, and each loss was a feature that simply did not
# happen rather than an error anyone could see.
#
# INHERITED: sent on frame 0, and after that only when the value changes. A
# trajectory writes chains once and 999 frames say nothing about them.
FRAME_INHERITED = (
    "plddts", "position_names", "residue_numbers", 
    "position_elements", "position_types", "chains", "bonds", "scatter",
    # ...and the raw side-chain atoms, when view(sidechains=True) asked for
    # them. INHERITED like the rest: a trajectory of one structure repeats its
    # own residues, and the payload is ~3x the coordinates, so sending it once
    # is the difference between a flag worth having and one nobody can afford.
    # The COEFFICIENTS are per frame - the browser rebuilds them against each
    # frame's backbone, which is what makes a side chain follow it.
    "sidechain_atoms",
)
# ...except this one, which is sent even when it is None, because "this frame
# has no confidence values" and "this frame says nothing, so keep the last
# ones" are different instructions.
FRAME_SEND_NONE = frozenset({"plddts"})
# ALWAYS: a property of the frame itself, sent whenever it is set. `align` is
# the REQUEST to superpose, which the browser acts on - see addFrame.
FRAME_ALWAYS = ("pae", "pae_n", "maps", "color", "align", "allow_reflection")

# ============================================================================
# RESIDUE x RESIDUE MAPS
# ============================================================================
# The panel draws an N x N matrix over residues, one BYTE per cell, and PAE is
# one of them. `per_unit` is the codec - `byte = round(value * per_unit)`,
# clamped to 0-255 - so a map's storage domain is `0 .. 255 / per_unit`: PAE
# is 8 bytes an Angstrom (0-31.875 A) and a probability is 255, which is 0-1
# exactly.
#
# 🔴 AND THE LIMITS TRAVEL WITH THE DATA. panels/heatmap.js has this table too,
# because it also holds the ramp and the label - but the CODEC is the one part
# the two ends must agree on to the bit, and two tables that must agree are
# two tables that can disagree. The browser uses the vmin/vmax that ARRIVED
# and falls back to its own only for a map some other caller wrote by hand.
MAP_LIMITS = {"pae": (0.0, 255.0 / 8.0), "contact": (0.0, 1.0)}
MAP_LIMITS_DEFAULT = (0.0, 1.0)   # a probability, which most of them are


# ============================================================================
# THE SLOT LAYOUT, AS ONE SHAPE: {"views": [...], "count": n or None}
# ----------------------------------------------------------------------------
# A viewer is an ordered list of slots (src/parts/slots.js) and this is the
# standing choice about them: which view each one shows, and how many there
# are. Two questions, two fields, deliberately - they were ONE field for a
# release (`small: "none"` meant both "slot 2 shows nothing" and "there is no
# slot 2"), and a caller naming the first box kept accidentally answering the
# second.
#
# 🔴 AND THE FIRST VERSION'S SHAPE STILL ARRIVES HERE. `{"big": ..., "small":
# ...}` is in every session file and every notebook saved before the numbers,
# and it is what load_state hands back; `small` False or "none" is `count: 1`.
# Read, never written: what goes out is the list.
def _normalize_slots(spec):
    if spec is None:
        return None
    if isinstance(spec, dict) and ("views" in spec or "count" in spec):
        return {"views": list(spec.get("views") or []),
                "count": spec.get("count")}
    if isinstance(spec, dict):
        views, count = [], None
        for i, key in enumerate(("big", "small")):
            v = spec.get(key)
            if v is False or v == "none":
                count = i
                views.append(None)
            else:
                views.append(v)
        while views and views[-1] is None:
            views.pop()
        return {"views": views, "count": count}
    if isinstance(spec, (list, tuple)):
        return {"views": list(spec), "count": None}
    return {"views": [spec], "count": None}


def _map_cap(config):
    box = config.get("heatmap") or config.get("pae") or {}
    return max(int(box.get("size") or 300), 256)


def _encode_map(matrix, vmin, vmax, cap):
    """One matrix as (base64 of its bytes, how many RESIDUES it covers).

    Scaled and base64'd for the reason spelled out at the PAE call site, and
    resampled to `cap` for the reason spelled out beside it - the panel draws
    an n x n image into a box of `pae.size` pixels, so past that the browser
    was discarding the detail on every frame anyway. The residue count is the
    size BEFORE the resample, because a box dragged on the plot is a range of
    residues and the two stop being the same number.
    """
    arr = np.asarray(matrix, dtype=float)
    span = (vmax - vmin) or 1.0
    scaled = np.clip(np.round((arr - vmin) / span * 255.0),
                     0, 255).astype(np.uint8)
    n = int(scaled.shape[0])
    if n > cap:
        scaled = _downsample_square(scaled, cap)
    return base64.b64encode(scaled.flatten().tobytes()).decode('ascii'), n


_SIDECHAIN_BACKBONE = frozenset(('N', 'CA', 'C', 'O', 'OXT'))


def _sidechain_atoms(residue):
    """One residue's side chain, as the browser's table builder wants it.

    RAW ATOMS, not a table. buildSidechainTable (src/io/sidechains.js) stores
    each atom in the residue's OWN BACKBONE FRAME, using localFrame from the
    cartoon - so the coefficients follow the backbone through a trajectory, an
    alignment and a re-centring. Porting that to Python would be a second copy
    of the geometry, which is how the SAM cofactor came to draw as one sphere.

    The backbone is dropped here rather than there: it is three quarters of the
    atoms of a small residue, and the table has no use for it. PRO and HYP keep
    their N, which the builder needs to close the ring - it asks for it by name
    through SIDECHAIN_KEEP_BACKBONE, so this cannot drop it.
    """
    keep = 'N' if residue.name in ('PRO', 'HYP') else None
    out = []
    for a in residue:
        nm = a.name
        if nm in _SIDECHAIN_BACKBONE and nm != keep:
            continue
        if a.element.name.upper() in ('H', 'D'):
            continue
        p = a.pos
        out.append([nm, round(p.x, 2), round(p.y, 2), round(p.z, 2),
                    a.element.name.upper()])
    return out


def _downsample_square(a, k):
    """An n x n uint8 matrix as k x k, by area average. k < n.

    Block boundaries are `arange(k+1) * n // k`, so the blocks differ in size
    by at most one and none is empty - which is what lets reduceat do it in
    two passes instead of a Python loop over a million cells.
    """
    n = a.shape[0]
    bounds = (np.arange(k + 1) * n) // k
    counts = np.diff(bounds).astype(np.float64)
    rows = np.add.reduceat(a.astype(np.uint32), bounds[:-1], axis=0) / counts[:, None]
    cells = np.add.reduceat(rows, bounds[:-1], axis=1) / counts[None, :]
    return np.clip(np.round(cells), 0, 255).astype(np.uint8)


def _strip_advanced_color(holder, advanced_color):
    """Remove the chains and positions named in `advanced_color` from `holder`.

    The caller has already parsed `chain=` / `position=` into the same shape a
    SET would have written, with None where the colour would be - so clearing
    reuses every bit of that parsing rather than growing a second copy of it
    that could disagree about what a 2-tuple means.

    An advanced colour that loses its last entry becomes no colour at all,
    rather than an empty map: `{"type": "advanced", "value": {}}` is a colour
    as far as everything downstream is concerned, and would keep the object out
    of whatever the default colouring is.
    """
    existing = holder.get("color")
    if not existing or existing.get("type") != "advanced":
        # Nothing selective to strip: a literal or a mode is all-or-nothing
        holder["color"] = None
        return
    value = existing.get("value", {})
    for key in ("chain", "position"):
        if key not in advanced_color:
            continue
        target = value.get(key)
        if not isinstance(target, dict):
            continue
        for k in advanced_color[key]:
            # ...both spellings of the key: JSON has already made ints strings
            # in anything that has been through save_state or a round trip.
            target.pop(k, None)
            target.pop(str(k), None)
            if isinstance(k, str) and k.isdigit():
                target.pop(int(k), None)
        if not target:
            value.pop(key, None)
    holder["color"] = {"type": "advanced", "value": value} if value else None


class view:
    def __init__(self, size=(400,400), controls=True, box=True,
        color="auto", colorblind=False, ss_palette=None, style="tube", preset=None, smooth=None, thickness=None, sheet_flat=None, pencil=None, arrows=True, base_plates=None, detail=4, fade=0, highlight=None, outline_tint=None,
        shadow=True, shade=None, shadow_strength=0.5,
        outline=None, width=None, ortho=0.5, gpu=True, bg=None, rotate=False, autoplay=False,
        heatmap=None, heatmap_size=300, pae=None, pae_size=None,
        plddt=None, plddt_size=300,
        scatter=None, scatter_size=300, overlay=False, multi=False, cyclic=True,
        sidechains=False, selection=False,
        persistence=True, id=None, cutoffs=None, slots=None,
    ):
        """
        Initialize a py2Dmol viewer.

        Args:
            size (tuple): Canvas dimensions (width, height) in pixels. Default (400, 400).
            controls (bool): Show playback controls. Default True.
            box (bool): Show bounding box. Default True.
            color (str): Color mode - "auto", "chain", "rainbow", "plddt", "deepmind", "entropy", "ss" (secondary structure). Default "auto".
            colorblind (bool): Use colorblind-friendly palette. Default False.
            ss_palette (str): Named palette for the "ss" colour mode -
                "pymol" (red/yellow/green, the default) or "jmol"
                (magenta/yellow/white). The SSE dropdown in the Style panel
                while colouring by SSE.
            base_plates (bool): Draw DNA/RNA base plates (the rungs of a
                duplex). None (default) leaves the renderer's default (on).
                The Bases toggle in the Style panel.
            thickness (float): Cartoon slab thickness in Angstroms (default
                0, flat single-sheet ribbons). Raise it for solid slabs.
            detail (int): Cartoon subdivisions per residue, 2-8 (default 4).
                Higher is smoother and proportionally slower. 2 is the
                geometric floor - below it a helix cannot represent its own
                coil and the depth sort has nothing to cut on.
            fade (float): Depth fade, 0-1 (default 0 = off) - geometry
                further back pales toward the page. The Fade slider.
                Lower is deliberately faceted and proportionally faster. Values
                above 0.5 are clamped: past the tuned value the extra stations
                cost time without changing the drawn curves.
            smooth (bool): Smooth shading gradients; False draws one flat
                tone per cartoon face (cel shading) - the Smooth toggle.
                Defaults to False for style="cartoon", True otherwise.
            highlight (float): Brightness lift on faces pointing at the light,
                >= 0 (default 1.8). 0 restores the old behaviour where the base
                colour was the ceiling and lighting could only darken.
            outline_tint (float): Cartoon outline colour, 0-1 (default 0.0).
                0 inks pure black; 1 uses a 0.7 tint of the element's own
                colour, matching ribbon mode.
            preset (str): Named cartoon preset, the Preset dropdown in the
                Style panel - "richardson" (the default for style="cartoon":
                the hand-drawn convention of flat wide helices, thick arrowed
                strands, thin round loops), "ribbon" (plain cartoon) or "3d"
                (solid shaded geometry: thickness 1.0, no outline, smooth
                shading, flat sheets, on a black page). Implies
                style="cartoon". An explicit argument always wins over it.

                You can pass these to style= instead - style="ribbon" is the
                same as preset="ribbon" - and that is usually the clearer way
                to say it.
            style (str): Render style - "tube" (smooth backbone trace) or
                "cartoon" (secondary-structure cartoon: helix/strand ribbons,
                loop tubes). Default "tube". These are the only two, because
                they are the only two draw paths; richardson is a preset.
            shadow (bool): Ribbon cast-shadow effect. Default True.
            shade (float): Cartoon directional shading strength, 0-1
                (default 1). 0 is flat colour; 1 is full light, highlight and
                inner shadow, paired with `highlight` in the panel).
            shadow_strength (float): Shadow intensity 0-1. Default 0.5.
            outline (str): Outline mode - "none", "partial", "full". Default "full".
            bg (str): Page background - "white", or "black" (the default
                for preset="3d"). Black
                inks outlines in white and fades depth toward black. The Dark
                toggle.
            width (float): Line width. Default 3.0.
            ortho (float): Orthographic projection strength 0-1. Default 0.5.
            rotate (bool): Auto-rotate the structure. Default False.
            autoplay (bool): Auto-play animation on load. Default False.
            heatmap (bool): show the residue x residue heatmap panel - the
                PAE and any other map a frame carries. Default False.
            heatmap (bool | str): show the heatmap panel (PAE, contact, ...).
                True puts it BESIDE the structure; **"tab"** puts it on a tab
                over a single viewer instead, which is the same picture in
                half the width -- every view is on the tab strip either way.
            heatmap_size (int): what a MAP is, in pixels - the panel outside a
                slot, and how far a wider matrix is resampled on the way over.
                Default 300. It is NOT the size of the second box: every slot
                is the size this viewer asked for (`size`), and each can be
                dragged from its own corner. Raise it for a big viewer, where
                a 300-cell matrix is drawn up to a larger box.
            pae (bool): the old name for `heatmap`; still accepted.
            pae_size (int): the old name for `heatmap_size`; still accepted.
            scatter (bool/dict): Enable scatter plot. Default None.
            scatter_size (int): Scatter plot size in pixels. Default 300.
            slots (int): how many boxes the viewer has - 1 puts every view on
                the tab strip over the one box, 2 is the structure with a
                panel beside it. Default 2, or 1 when the panel was asked for
                as a tab (`heatmap="tab"`). Which view goes in which is
                `set_slots`.
            overlay (bool): Enable overlay mode (show all frames simultaneously). Default False.
            multi (bool): Draw every object at once rather than one at a time.
                Default False. `overlay` is about FRAMES of one object; this is
                about OBJECTS - two structures added under different names,
                both on screen, the camera widened to take them both in. The
                same thing the website's Multi button does. See show_objects()
                for naming a subset.
            selection (bool): Show the selection panel, and let a click on the
                canvas pick a residue. Default False.

                ONE KEY FOR BOTH, because they are one decision: the panel is
                what shows, acts on and clears a selection, and a click that
                makes one with none of those available is worse than no click -
                which is why picking has always been off in a notebook.

                What the panel gives you is the website's: colour (a PyMOL
                palette, or a scheme, on the main chain and the side chains
                separately), Show/Hide per part, element colours, base plates,
                a secondary-structure override, contacts between a pair, Find
                interactions, and Copy / Cut / Delete. Every one of those is a
                verb the library already had; until now only index.html could
                reach them.

                It costs about 44 KB in the payload, which a notebook pays once
                per document rather than once per viewer.

            sidechains (bool): Carry each residue's side-chain atoms, so they
                can be drawn and so Focus can measure side chain to side chain
                rather than trace to trace. Default False.

                THIS IS THE DATA, NOT THE DRAWING. With it on, name the ones
                you want with show_sidechains() / hide_sidechains(), or let
                focus() pick a neighbourhood's for you. Without it there is
                nothing to draw and show_sidechains() says so.

                THE COST IS PER FRAME, because side-chain atoms are
                coordinates and every frame's differ: a 251-residue design goes
                from 9.0 KB a frame to 37.2, so six frames is 54 KB against 223
                and a hundred would be 2.8 MB. A notebook inlines the payload,
                so that is paid in the .ipynb.

                A VIEWER-WIDE setting rather than a per-load one: the table is
                per FRAME with no inheritance, so a viewer holding some frames
                with side chains and some without would make them appear and
                vanish as the reader steps through.
            cyclic (bool): Close a chain end to end when its termini are within
                bonding range - a cyclic peptide drawn as the ring it is rather
                than as a line with two loose ends. Default True. The Cyclic
                toggle in the Style panel is the same setting.
                RENAMED in 2.0.0 from `detect_cyclic`, to match the toggle and
                the rest of view(), where every argument names a state rather
                than an action.
            persistence (bool): If True (default), each incremental update uses a fresh output
                                cell (classic behavior). If False, updates reuse a single hidden
                                cell (mailbox) to avoid output bloat.
            id (str): Custom viewer ID. If None, auto-generated. Default None.
            cutoffs (dict): Maximum distances (Å) for drawing bonds. Keys:
                            "protein_bond" (CA-CA, default 5.0),
                            "nucleic_bond" (C4'-C4', default 7.5),
                            "ligand_bond" (heavy-atom). Left unset, bonds are
                            judged per element pair - S-S out to 2.4 A, C-O to
                            1.65, C-I to 2.4 - from src/io/bonds.js, the same
                            table the file parser uses. Give a number and that
                            number is used for every pair, as it always was.
        """
        # THE OLD SPELLINGS FOLD INTO THE NEW ONES HERE, once, so everything
        # below this line deals with `heatmap` alone. `pae`/`pae_size`
        # default to None precisely so that "not passed" can be told from
        # "passed as False/300" - without that, `pae=False` would silently
        # switch off a panel that `heatmap=True` had just asked for.
        if pae is not None:
            heatmap = pae
        if pae_size is not None:
            heatmap_size = pae_size

        # 🔴 AND "tab" IS HOW YOU ASK FOR ONE BOX, because it is the word on
        # the control and it sits in the argument the caller is already
        # writing. `slots=1` says the same thing and nobody guesses it: a
        # reader thinks "put the heatmap on a tab", not "give me one slot".
        # A misspelling raises rather than quietly drawing the other layout.
        # Did the caller say anything about the panel? `None` on both means no,
        # and that is what lets the answer be settled at show() time instead.
        self._heatmap_asked = heatmap is not None or pae is not None
        self._slots_asked = slots is not None
        tabbed = False
        for _name, _v in (("heatmap", heatmap), ("pae", pae)):
            if isinstance(_v, str):
                if _v.lower() not in ("tab", "tabs"):
                    raise ValueError(
                        f'{_name} takes True, False, or "tab" for one box with'
                        f' the panel on a tab - not {_v!r}')
                tabbed = True
        if tabbed:
            heatmap = True
        if slots is None:
            slots = 1 if tabbed else 2

        # Normalize heatmap_size: if tuple/list, use first value; else as-is
        if isinstance(heatmap_size, (tuple, list)) and len(heatmap_size) > 0:
            heatmap_size = int(heatmap_size[0])
        else:
            heatmap_size = int(heatmap_size)

        # Normalize scatter_size: if tuple/list, use first value; otherwise use as-is
        if isinstance(scatter_size, (tuple, list)) and len(scatter_size) > 0:
            scatter_size = int(scatter_size[0])
        else:
            scatter_size = int(scatter_size)


        # ONE FLAT LIST OF STYLES, and inside it is still a pair.
        #
        # There are two DRAW PATHS - "tube" (the backbone trace) and the cartoon
        # - and the cartoon has three PRESETS, which are per-SS profiles and
        # settings. That split is real inside the renderer and it stays there.
        #
        # It was never worth making a caller hold. "cartoon" on its own is not a
        # look: choosing it means richardson with extra steps, and two arguments
        # that have to agree are two arguments that can disagree. So style= takes
        # any of the four names, and "cartoon" remains as a synonym for the
        # default one.
        STYLE_ALIASES = {
            "tube": ("tube", None),
            "cartoon": ("cartoon", "richardson"),
            "richardson": ("cartoon", "richardson"),
            "ribbon": ("cartoon", "ribbon"),
            "3d": ("cartoon", "3d"),
        }
        if style not in STYLE_ALIASES:
            raise ValueError(
                f'Invalid style "{style}" - expected one of '
                + ", ".join(f'"{k}"' for k in STYLE_ALIASES) + ".")
        # preset= still works and still wins, which is what it has always done:
        # naming one implies the cartoon path.
        if preset is not None and preset not in ("richardson", "ribbon", "3d"):
            raise ValueError(
                f'Invalid preset "{preset}" - expected "richardson", "ribbon" or "3d".')
        if preset is not None:
            style = "cartoon"
        else:
            style, preset = STYLE_ALIASES[style]
        is3d = preset == "3d"
        # Richardson scales its per-SS thickness ratios by this value, so the
        # usual default of 0 (flat ribbons) would cancel the preset. An
        # explicit thickness - 0 included - is still honoured.
        if thickness is None:
            thickness = 0.7 if preset == "richardson" else (1.0 if is3d else 0)
        # Beta-strand flattening. Real strands pleat; the Richardson drawings
        # show them flat, so the preset defaults to mostly flat and every other
        # style leaves the backbone alone.
        # Richardson outlines are a dark tint of the element's own colour.
        if outline_tint is None:
            outline_tint = 0.8 if preset == "richardson" else 0.0
        # outline MODE ("full"/"partial"/"none"); the 3d preset draws no ink
        if outline is None:
            outline = "none" if is3d else "full"
        # The 3d preset is solid shaded geometry, meant to be seen on black -
        # the GUI preset sets the same thing. An explicit bg still wins, which
        # is why the parameter defaults to None rather than to "white".
        if bg is None:
            bg = "black" if is3d else "white"
        # Loop cross-section shading: 0 square, 1 tubular.
        # Detail is an integer 2-8 (2 = the geometric floor, see MIN_SUB in
        # cartoon/geom.js; 8 restores the old smooth sampling).
        detail = min(8, max(2, int(round(float(detail)))))
        fade = float(fade)
        if not 0.0 <= fade <= 1.0:
            raise ValueError("fade must be between 0.0 (off) and 1.0 (far side fully faded).")
        # Poster (flat tone banding) suits the plain cartoon; Richardson shades
        # smoothly and gets its texture from the pencil grain instead.
        # smooth = gradient shading (the Smooth toggle)
        if smooth is None:
            # richardson and 3d shade smoothly; the plain "ribbon" preset is the
            # flat-banded one. Tube ignores this. Written against the STYLE when
            # richardson WAS a style - now that every preset shares
            # style="cartoon", that test put richardson in the flat branch.
            smooth = (style != "cartoon") or preset in ("richardson", "3d")
        # WIDTH IS NOT PYTHON'S TO DECIDE. This substituted 2.0 for richardson
        # against LOOK_DEFAULTS' PRESET_WIDTH of 3.0, which geom.js states is
        # "the same in all three" - a fourth copy of the preset numbers, and a
        # stale one. A config value WINS over the look in the constructor, so
        # the stale 2.0 beat the table every time, and a viewer BUILT as
        # richardson drew a thinner ribbon than one SWITCHED to it. Left unset,
        # so the browser reads its own table - which is the same reason the
        # duplicate in core/mol.js was removed once already.
        if highlight is None:
            highlight = 3.0 if preset == "richardson" else (2.0 if is3d else 1.8)
        if shade is None:
            # mirrors LOOK_DEFAULTS: richardson models more lightly than a
            # rendered solid. Sending a flat 1.0 here made view(preset=...)
            # disagree with the identical preset chosen in the GUI.
            shade = 0.7 if preset == "richardson" else 1.0
        else:
            shade = float(shade)
            if not 0.0 <= shade <= 1.0:
                raise ValueError(
                    "shade must be between 0.0 (flat colour) and 1.0 (full shading)."
                )
        # Coloured-pencil paper grain. Reproduced in SVG export as an
        # feTurbulence filter, so raster and vector output match.
        if pencil is None:
            pencil = 1.0 if preset == "richardson" else 0.0
        pencil = max(0.0, min(1.0, float(pencil)))
        if sheet_flat is None:
            sheet_flat = 1.0 if (preset == "richardson" or is3d) else 0.0
        sheet_flat = max(0.0, min(1.0, float(sheet_flat)))
        thickness = float(thickness)
        if thickness < 0:
            raise ValueError("thickness must be >= 0 (0 draws flat single-sheet ribbons).")
        smooth = bool(smooth)
        highlight = float(highlight)
        if highlight < 0:
            raise ValueError("highlight must be >= 0 (0 = no brightening above the base color).")
        outline_tint = float(outline_tint)
        if not 0.0 <= outline_tint <= 1.0:
            raise ValueError("outline_tint must be between 0.0 (black) and 1.0 (element color).")
        if ss_palette is not None and ss_palette not in ("pymol", "jmol"):
            raise ValueError(
                f'Invalid ss_palette "{ss_palette}" - expected "pymol" or "jmol".')
        if base_plates is not None:
            base_plates = bool(base_plates)
        if bg not in ("white", "black"):
            raise ValueError(f'Invalid bg "{bg}" - expected "white" or "black".')

        # Create nested config (accepts flat kwargs for backward compat)
        self.config = _nest_config(
            size=size,
            controls=controls,
            box=box,
            color=color,
            colorblind=colorblind,
            style=style,
            thickness=thickness,
            sheet_flat=sheet_flat,
            arrows=bool(arrows),
            pencil=pencil,
            detail=detail,
            fade=fade,
            smooth=smooth,
            highlight=highlight,
            outline_tint=outline_tint,
            ss_palette=ss_palette,
            base_plates=base_plates,
            # the RESOLVED preset, not just 3d: the viewer derives the
            # richardson geometry profile (cartoonRichardson) from this, so
            # sending None for richardson gave its slider values without its
            # geometry - it used to ride in on style="richardson" instead.
            preset=preset,
            shadow=shadow,
            shade=shade,
            shadow_strength=shadow_strength,
            outline=outline,
            width=width,
            ortho=ortho,
            gpu=gpu,
            bg=bg,
            rotate=rotate,
            autoplay=autoplay,
            heatmap=heatmap,
            heatmap_size=heatmap_size,
            # 🔴 NAMED HERE OR THROWN AWAY. `_nest_config` is called with
            # explicit keywords, so a parameter this call does not name is
            # a parameter the viewer never hears about - the same shape as
            # `align`, `maps` and the per-atom columns, each of which was
            # a working feature that did nothing on one path.
            plddt=plddt,
            plddt_size=plddt_size,
            scatter=scatter,
            scatter_size=scatter_size,
            overlay=overlay,
            selection=selection,
            multi=multi,
            cyclic=cyclic,
            cutoffs=cutoffs,
        )
        
        # Add viewer_id to root level
        import uuid
        if id is not None:
            self.config["viewer_id"] = str(id)
        else:
            self.config["viewer_id"] = str(uuid.uuid4())
        
        # The viewer's mode is determined by when .show() is called.
        self.objects = []                 # Store all data
        self._current_object_data = None  # List to hold frames for current object
        self._is_live = False             # True if .show() was called *before* .add()
        # SOMEONE ELSE IS ARRANGING THE DISPLAY - a grid, collecting viewers to
        # lay out together. Two things follow, and they used to be spelled by
        # setting _is_live, which meant both of them wrongly: from_pdb must not
        # show the viewer on its own, AND add() must not emit a live update,
        # because there is no viewer on the page yet to receive one. Grid.show()
        # calls _mark_published() afterwards, which is when live begins.
        self._managed = False
        self._data_display_id = None      # For updating data cell only (not viewer)

        # Track sent frames and metadata to enable true incremental updates
        self._sent_frame_count = {}       # {"obj_name": num_frames_sent}
        self._frame_colors_cache = {}     # id(obj) -> (frames, n scanned, {frame: colour})
        self._sent_metadata = {}          # {"obj_name": {metadata_dict}}
        self._live_seq = 0                # Monotonic sequence for deduplication
        self._mailbox_handle = None       # DisplayHandle for mailbox (persistence=False)
        self._latest_output_handle = None   # DisplayHandle of last add() for replace() updates (persistence=True)
        self._persistence = bool(persistence)
        # SHARE THE LIBRARY, ALWAYS. This was a flag, then gated on being able
        # to ask the page, and both were ways of choosing the wrong answer:
        # _can_ask_the_page only checked that eval_js EXISTS, and the ping's
        # answer was then treated as a veto - so in Colab, where it exists and
        # the ping went unanswered, nothing ever shared.
        #
        # Sharing costs nothing where it cannot help. In Jupyter every cell
        # output lives in ONE document, so the borrower's first line - is
        # initializePy2DmolViewer already a function - is true and it does
        # nothing at all. In Colab the outputs are separate frames and the
        # channel carries it, which was measured there: 440,215 bytes, 1 ms.
        #
        # tests/colab.py patches this to reach the unshared path.
        self._share_library = True
        # THE SLAB IS THE VIEWER'S, not an object's - it is a property of the
        # camera, and it survives switching between objects. Held as a SELECTOR
        # rather than as two depths: the renderer refits it every frame from the
        # residues it names, so it stays over them as the structure turns.
        self._clip = None
        self._sent_clip = False          # not None: None is a value it can take
        # WHICH OBJECTS ARE ON SCREEN is the viewer's too, for the same reason,
        # and it is held as an explicit list: `show_objects()` resolves "all of
        # them" at the moment of the call, so nothing downstream has to know a
        # second spelling. None is the default - the current object, alone.
        self._shown_objects = None
        self._sent_shown_objects = False
        # ...AND WHAT IS BEING LOOKED AT. The viewer's too, for the same reason
        # the slab is: it is the camera and the drawing, not any one object.
        self._focus = None
        self._sent_focus = False
        # ...AND WHICH VIEW IS IN WHICH SLOT - the structure, a map, the
        # scatter plot, one per numbered slot (src/parts/slots.js). A standing
        # choice, so it is state and diffed like the slab rather than queued
        # like orient().
        # 🔴 `slots=1` IS ONE BOX, AND IT IS NOT THE DEFAULT - MEASURED.
        # A second box is a concept this API should not make a reader hold:
        # every view is on the tab strip over the first one, so another
        # box is a second copy of that strip and doubles a width the caller
        # just declared (view(size=(420, 420)) with a map is 840px of viewer
        # without being asked). It was tried as the default and reverted:
        # a parked panel releases its decoded matrix by design, so
        # view(pae=True) came up with the structure alone and the PAE a tab
        # away - which is the picture that flag exists to draw.
        # tests/minimal_input.py said so in one line, both ways round.
        #
        # So it is a word you add when one box is what you want, which is
        # what a notebook cell with its own size usually wants.
        # A COUNT, and nothing else - which view goes where is set_slots.
        # Two is what every shell we ship provides (the canvas box and the
        # panel box); the ceiling is theirs rather than this file's, so the
        # message names it.
        if not isinstance(slots, int) or isinstance(slots, bool) or slots < 1:
            raise ValueError(f"slots is how many boxes you want, 1 or more"
                             f" - not {slots!r}")
        if slots > 2:
            raise ValueError(f"slots must be 1 or 2: the shells ship two boxes"
                             f" (the canvas and the panel), not {slots}")
        self._slots = None if slots == 2 else {"views": [], "count": slots}
        self._sent_slots = False
        # ...AND WHICH RESIDUES SHOW THEIR SIDE CHAINS, as an ordered list of
        # requests rather than a resolved set. show/hide are RELATIVE verbs -
        # they add to and subtract from what is drawn now - so the state is
        # the sequence, and replaying it in order is what reproduces it. Only
        # the ones past the watermark are sent on the live path; the static
        # payload carries the whole list, which is why a reopened notebook
        # comes back with the same side chains out.
        self._sidechains = []
        self._sent_sidechains = 0
        # ...AND THE PLUGINS' PAYLOADS, keyed by plugin name. VIEWER-level, never
        # on an object: see the note above register_plugin. {} for a viewer that
        # uses none, and then nothing about plugins is written anywhere.
        self._plugins = {}
        # ...and what of them the PAGE has: the payloads as last sent, and the
        # plugins whose JavaScript is on it. The live path sends the difference,
        # so an option changed after show() reaches the viewer without re-sending
        # a payload that may be a whole isosurface.
        self._sent_plugins = {}
        self._sent_plugin_sources = {}
        # ...AND WHETHER THE PAYLOAD CARRIES SIDE-CHAIN ATOMS. Read by
        # _parse_model, the only thing that can collect them, and a VIEWER-wide
        # setting rather than a per-load one: the table is per FRAME with no
        # inheritance (see _resolvedFrame), so a viewer holding some frames
        # with side chains and some without would make them appear and vanish
        # as the reader steps through.
        self._capture_sidechains = bool(sidechains)
        # AND THE ORIENTATION IS AN ACTION, NOT A STATE. The other two are
        # compared against what was last sent and skipped when unchanged; the
        # same orient() asked for twice means fly there twice, so it is queued
        # and cleared on send rather than diffed.
        self._orient_request = None
        self._view_request = None


    def _emit_to_output(self, html_content: str, payload_json: Optional[str] = None, update_last_add: bool = False,
                        carries_frames: bool = True) -> None:
        """
        Emit HTML to output based on persistence mode.

        Uses DisplayHandle.update() throughout for safety and simplicity.

        Args:
            html_content (str): HTML content to emit (usually JavaScript)
            payload_json (str, optional): JSON payload for mailbox mode
            update_last_add (bool): If True, this is a replace() operation
            carries_frames (bool): False for an update with no new frame (a
                colour, a plugin payload). It gets a cell of its own and is NOT
                the cell a later replace() overwrites - that would delete it,
                and a reopened notebook would replay the frame without it.

        Behavior:
            persistence=True + add():
                - display() → creates NEW cell, stores handle
            
            persistence=True + replace():
                - handle.update() → updates last add() cell

            persistence=False (both add/replace):
                - First time: display() → creates mailbox, stores handle
                - Subsequent: handle.update() → updates mailbox

        Note: Using handles instead of display_id strings prevents accidentally
        updating the wrong cell.
        """
        viewer_id = self.config["viewer_id"]
        
        if self._persistence:
            if update_last_add and self._latest_output_handle:
                # Replace mode: Update existing add() output
                self._latest_output_handle.update(HTML(html_content))
            else:
                # Add mode: Create new output with display_id and store handle
                display_id = f"py2dmol_add_{viewer_id}_{self._live_seq}"
                handle = display(HTML(html_content), display_id=display_id)
                if carries_frames:
                    self._latest_output_handle = handle
                self._live_seq += 1  # Increment for next unique display_id
        else:
            # Mailbox mode: Use handle.update() for all operations
            if not self._mailbox_handle:
                # First time: create mailbox with display_id and store handle
                display_id = f"py2dmol_mailbox_{viewer_id}"
                if payload_json:
                    mailbox_html = (
                        f'<script id="py2dmol_live_{viewer_id}" type="application/json" style="display:none">{payload_json}</script>'
                        f'{html_content}'
                    )
                else:
                    mailbox_html = html_content
                self._mailbox_handle = display(HTML(mailbox_html), display_id=display_id)
            else:
                # Update existing mailbox
                if payload_json:
                    mailbox_html = (
                        f'<script id="py2dmol_live_{viewer_id}" type="application/json" style="display:none">{payload_json}</script>'
                        f'{html_content}'
                    )
                else:
                    mailbox_html = html_content
                self._mailbox_handle.update(HTML(mailbox_html))

    def _get_data_dict(self):
        """
        Serializes the current coordinate state to a dict, omitting
        any attributes that are None.
        """
        payload = {}
        
        # Coords are mandatory
        if self._coords is not None:
            payload["coords"] = np.round(self._coords, 2).tolist()
        else:
            # If there are no coordinates, return an empty dict
            return {}

        # ...and how the browser should place it: superpose on the previous
        # frame, and whether a mirrored fit is acceptable. Only when asked, so a
        # single-frame object carries neither.
        if getattr(self, "_align", False):
            payload["align"] = True
            if getattr(self, "_allow_reflection", False):
                payload["allow_reflection"] = True

        # Optional attributes
        if self._plddts is not None:
            payload["plddts"] = np.round(self._plddts, 0).astype(int).tolist()

        if self._chains is not None:
            payload["chains"] = list(self._chains)

        if self._position_types is not None:
            payload["position_types"] = list(self._position_types)

        if self._pae is not None:
            # SCALED TO 0-255 (x8), then BASE64. The scaling is the panel's own
            # storage - panels/heatmap.js keeps a Uint8Array at 1/8 A and its colour
            # map divides by 8 - and it was chosen against a list of floats,
            # which it does beat. Against JSON TEXT it is the wrong way round:
            # multiplying by eight costs a DIGIT PER VALUE, and a PAE is N^2 of
            # them.
            #
            # Measured on AF-Q5VSL9 (837x837, 700,569 values), which is 72% of
            # the demo notebook on its own:
            #
            #   list of ints, ", " separators   3,048 KB   (what shipped)
            #   ...compact separators           2,364 KB
            #   ...as 0-31 instead of 0-248     1,732 KB
            #   base64 of the bytes               912 KB
            #
            # A base64 string is also exactly what the panel wants: one atob
            # and it has its Uint8Array, where a list of a million numbers has
            # to be walked. The three forms setData already took - a nested
            # list of floats, a flat list of scaled ints, a Uint8Array - all
            # still work, so an older payload still draws.
            cap = _map_cap(self.config)
            payload["pae"], payload["pae_n"] = _encode_map(
                self._pae, *MAP_LIMITS["pae"], cap)

        # ...and every OTHER map of the same shape. Same codec, same cap, and
        # each carries the per_unit it was encoded with - see MAP_PER_UNIT.
        if self._maps:
            cap = _map_cap(self.config)
            packed = {}
            for key, (m, opts) in self._maps.items():
                if m is None:
                    continue
                lo, hi = MAP_LIMITS.get(key, MAP_LIMITS_DEFAULT)
                if opts.get("vmin") is not None:
                    lo = float(opts["vmin"])
                if opts.get("vmax") is not None:
                    hi = float(opts["vmax"])
                data, n = _encode_map(m, lo, hi, cap)
                entry = {"data": data, "n": n, "vmin": lo, "vmax": hi}
                # ...and what it should LOOK like, which the panel cannot
                # guess: colour stops and the name on its tab. Sent only when
                # asked for, so a map that says nothing takes the built-in
                # scale for its key (or the generic grey for a key the panel
                # has never heard of).
                if opts.get("colors"):
                    entry["colors"] = opts["colors"]
                for ax in ("xlabel", "ylabel"):
                    if opts.get(ax) is not None:
                        entry[ax] = str(opts[ax])
                # ...and the chain layout the MATRIX was built for, which is a
                # different question from the one the drawn structure answers:
                # a map can be on screen beside an object of another length.
                # Per RESIDUE, like `chains` itself - the panel crosses to
                # cells with residueToCell, so a resampled matrix still rules
                # its boundaries in the right places.
                if opts.get("chains"):
                    entry["chains"] = [str(c) for c in opts["chains"]]
                packed[key] = entry
            if packed:
                payload["maps"] = packed

        if self._scatter is not None:
            payload["scatter"] = self._scatter  # Already in [x, y] format

        if self._position_names is not None:
            payload["position_names"] = list(self._position_names)

        if self._position_residue_numbers is not None:
            payload["residue_numbers"] = list(self._position_residue_numbers)

        # A LIGAND ATOM'S OWN NAME AND ELEMENT. Every other position stands for
        # a whole residue - its alpha carbon, its C4' - and has neither; these
        # are what colour-by-element reads for a ligand.
        if self._position_elements is not None:
            payload["position_elements"] = list(self._position_elements)

        if self._sidechain_atoms:
            payload["sidechain_atoms"] = self._sidechain_atoms

        return payload

    def _update(self, coords, plddts=None, chains=None, position_types=None, pae=None, scatter=None, align=True, position_names=None, residue_numbers=None, atom_types=None, allow_reflection=False, position_elements=None, sidechain_atoms=None, maps=None):
      """
      Updates the internal state with new data. Coordinates are kept in original space.
      The viewing angle is chosen in the browser, not here.
      The 'align' parameter controls whether subsequent frames are aligned to the first frame.

      Args:
          residue_numbers: PDB residue sequence numbers (resSeq), one per position.
                           For ligands, multiple positions may share the same residue number.
          atom_types: Backward compatibility alias for position_types (deprecated).
          align: If True, subsequent frames are aligned to the first frame.
                 Best view is ALWAYS computed for first frame regardless of this parameter.

      """
      # Backward compatibility: support atom_types as alias for position_types
      if atom_types is not None and position_types is None:
          position_types = atom_types

      # --- Coordinate Alignment ---
      #
      # NOT DONE HERE ANY MORE. Superposing each frame on the one before it is
      # Kabsch, and src/io/math.js has had a Kabsch since numeric.js was dropped -
      # so this ran a second implementation in numpy, on the way into a payload,
      # to produce coordinates the browser could have produced itself.
      #
      # addFrame in src/core/mol.js does it now, which is also the one funnel a
      # streamed frame arrives through. What travels is the REQUEST - align and
      # allow_reflection, per frame, exactly as they were passed to add().
      #
      # The viewing angle went the same way one commit earlier; see the note
      # where best_view used to be.
      self._coords = coords
      self._align = bool(align)
      self._allow_reflection = bool(allow_reflection)
      
      # --- Store Provided Data (or None) ---
      self._plddts = plddts
      self._chains = chains
      self._position_types = position_types

      # Normalize PAE to a 2D numpy float array so arithmetic in _get_data_dict
      # works correctly regardless of whether the caller passed a list-of-lists,
      # a plain list, or an ndarray.
      if pae is not None:
          pae_arr = np.asarray(pae, dtype=float)
          if pae_arr.ndim == 2:
              self._pae = pae_arr
          else:
              print(f"Warning: PAE must be a 2D matrix, got shape {pae_arr.shape}. "
                    "Did you pass `paes=data['pae']` instead of `paes=[data['pae']]`? Ignoring PAE.")
              self._pae = None
      else:
          self._pae = None

      # ...and every other residue x residue map, by name. Same shape as the
      # PAE and the same panel draws them; `maps={"contact": m}` is the door.
      # A map whose name is `pae` is the PAE - one field, not two, so the two
      # spellings cannot disagree about which matrix is on the PAE tab.
      if maps:
          normalized = {}
          for key, m in maps.items():
              if m is None:
                  continue
              # A MAP MAY DESCRIBE ITSELF. matplotlib's vocabulary, because
              # that is where this library's readers live:
              #
              #   {"data": m, "vmin": 0, "vmax": 30,
              #    "colors": ["#0000ff", "#ffffff", "#ff0000"],
              #    "xlabel": "Scored position"}
              #
              # `vmin`/`vmax` are the value bounds the bytes are encoded
              # against; `colors` is a list of stops, evenly spaced or each
              # given a position (`[[0, "#00f"], [0.5, "#fff"], [1, "#f00"]]`);
              # `xlabel`/`ylabel` caption the axes. All of them beat the
              # built-in scale for the key, so `pae` and `contact` can be
              # restyled without touching panels/heatmap.js, and a key the
              # panel has never heard of can look like anything.
              #
              # A bare matrix takes the defaults for its name (MAP_LIMITS),
              # which is a probability for anything the table does not know.
              opts = {}
              if isinstance(m, dict):
                  opts = {k: m.get(k) for k in
                          ("vmin", "vmax", "colors", "xlabel", "ylabel",
                           "chains")}
                  m = m.get("data")
                  if m is None:
                      continue
              arr = np.asarray(m, dtype=float)
              if arr.ndim != 2 or arr.shape[0] != arr.shape[1]:
                  print(f"Warning: map '{key}' must be a square 2D matrix, got "
                        f"shape {arr.shape}. Ignoring it.")
                  continue
              # 🔴 `maps={"pae": ...}` IS A FULL MAP ENTRY, NOT A SHORTCUT TO
              # `pae=`. It used to be diverted into self._pae so the two
              # spellings could not disagree - which also threw away the
              # vmin/vmax/colors/labels that came with it, i.e. exactly the
              # reason someone would write it that way. Both may now be set;
              # mapsOfFrame in panels/heatmap.js gives `maps.pae` precedence
              # over `frame.pae`, so which one wins is stated in one place.
              normalized[key] = (arr, opts)
          self._maps = normalized or None
      else:
          self._maps = None

      self._scatter = scatter
      self._position_names = position_names
      self._position_residue_numbers = residue_numbers
      self._position_elements = position_elements
      self._sidechain_atoms = sidechain_atoms

      # --- Final Safety Check (ensure arrays match coord length if provided) ---
      n_positions = self._coords.shape[0]
      
      if self._plddts is not None and len(self._plddts) != n_positions:
          print(f"Warning: pLDDT length mismatch. Ignoring pLDDTs for this frame.")
          self._plddts = None
      if self._chains is not None and len(self._chains) != n_positions:
          print(f"Warning: Chains length mismatch. Ignoring chains for this frame.")
          self._chains = None
      if self._position_types is not None and len(self._position_types) != n_positions:
          print(f"Warning: Position types length mismatch. Ignoring position types for this frame.")
          self._position_types = None
      if self._position_names is not None and len(self._position_names) != n_positions:
          print(f"Warning: Position names length mismatch. Ignoring position names for this frame.")
          self._position_names = None
      if self._position_residue_numbers is not None and len(self._position_residue_numbers) != n_positions:
          print(f"Warning: Residue numbers length mismatch. Ignoring residue numbers for this frame.")
          self._position_residue_numbers = None
      for attr, label in (("_position_elements", "Elements"),):
          value = getattr(self, attr)
          if value is not None and len(value) != n_positions:
              print(f"Warning: {label} length mismatch. Ignoring {label.lower()} for this frame.")
              setattr(self, attr, None)

    def _find_object_by_name(self, name):
        """Find and return object by name, or None if not found."""
        for obj in self.objects:
            if obj.get("name") == name:
                return obj
        return None

    def _object_metadata(self, obj: Dict[str, Any]) -> Dict[str, Any]:
        """Collect per-object metadata fields for incremental tracking and diffing."""
        frames = obj.get("frames", [])
        current_metadata = {}
        if obj.get("color") is not None:
            current_metadata["color"] = obj["color"]
        if obj.get("contacts") is not None:
            current_metadata["contacts"] = obj["contacts"]
        if obj.get("bonds") is not None:
            current_metadata["bonds"] = obj["bonds"]
        # set_sse() writes this and then asks for a broadcast, so it has to
        # travel with the other per-object metadata or the call did nothing
        # in live mode. Keys are stringified for JSON, as in the static path.
        if obj.get("sse"):
            current_metadata["sse"] = {
                str(k): v for k, v in obj["sse"].items()
            }
        if obj.get("pairs"):
            current_metadata["pairs"] = {
                str(k): v for k, v in obj["pairs"].items()
            }
        # ...and the ghosting, which is the same kind of thing by the same
        # argument: a map keyed by position index, set by set_opacity, and
        # useless anywhere but against this object.
        if obj.get("opacity"):
            current_metadata["opacity"] = {
                str(k): v for k, v in obj["opacity"].items()
            }
        # ...and each FRAME's own colour, which set_color(frame=N) writes.
        # A frame is delivered once and once only - _sent_frame_count sees
        # to that - so a colour set on a frame the viewer already has could
        # not travel by any route, and the call was silently lost on a live
        # viewer while working perfectly through show(). Compared as a whole
        # map by the change detection below, like every other field here.
        #
        # 🔴 SCANNED ONCE PER FRAME, NOT ONCE PER add(). This runs on every
        # live add(), and walking every frame made add() n cost n: 0.10 ms
        # an add() at 2,000 frames and 0.38 at 10,000 here, and seconds per
        # thousand adds on Colab by 18,000 (the ProteinEBM notebook). The scan
        # is kept per object and resumed from the last frame it counted - which
        # it re-reads, because replace() swaps that one - and starts over for
        # a different frames list, a shorter one, or after set_color(frame=),
        # the one thing that changes a frame already counted.
        cache = self._frame_colors_cache.get(id(obj))
        if cache is None or cache[0] is not frames or cache[1] > len(frames):
            start, frame_colors = 0, {}
        else:
            start, frame_colors = max(0, cache[1] - 1), cache[2]
            frame_colors.pop(str(start), None)
        for i in range(start, len(frames)):
            f = frames[i]
            if isinstance(f, dict) and f.get("color") is not None:
                frame_colors[str(i)] = f["color"]
        self._frame_colors_cache[id(obj)] = (frames, len(frames), frame_colors)
        frame_colors = dict(frame_colors)
        if frame_colors:
            current_metadata["frame_colors"] = frame_colors
        # ...and what this object does when the timeline runs past its
        # last frame (set_frame_policy). It decides which FRAME of this
        # object a timeline position resolves to, so it has to travel with
        # the rest or the call did nothing in live mode.
        if obj.get("frame_policy") is not None:
            current_metadata["frame_policy"] = obj["frame_policy"]
        if obj.get("scatter_config") is not None:
            current_metadata["scatter_config"] = obj["scatter_config"]
        if obj.get("rotation_matrix") is not None:
            current_metadata["rotation_matrix"] = obj["rotation_matrix"]
        if obj.get("center") is not None:
            current_metadata["center"] = obj["center"]
        return current_metadata

    def _live_post_js(self, op: str, args_js: str) -> str:
        """The JavaScript that carries one live update to the viewer's iframe.

        BroadcastChannel does not retain, so a post made before the viewer's
        iframe opened its channel is gone. On a notebook reopen every output
        iframe loads at once and an update cell - a kilobyte - routinely beats
        the viewer's half megabyte, which is how a reopened live session came
        back empty. So the viewer announces itself with viewerReady and what
        the cells hold is posted again on hearing it.

        🔴 ONE CHANNEL PER VIEWER PER DOCUMENT, NOT ONE PER add(). Each update
        used to open its own channel and keep it alive with a listener, so a
        document running these scripts held one open channel - and that
        update's frames - for every add() ever made, and BroadcastChannel
        delivers each post to every OTHER open channel of the same name, so
        add() number n paid for the n-1 before it. A sampler streaming tens of
        thousands of frames (the ProteinEBM notebook) is exactly that.
        `window.__py2dmolTx[vid]` is the one channel, and `held` is what it
        replays: with persistence=False only the latest update - the mailbox
        is one cell, overwritten, so a reopen can replay nothing older - and
        with persistence=True every update, each being its own cell.
        """
        keep_all = "true" if self._persistence else "false"
        return (
            'try{const T=(window.__py2dmolTx=window.__py2dmolTx||{});let t=T[vid];'
            'if(!t){t=T[vid]={ch:new BroadcastChannel("py2dmol_"+vid),held:new Map()};'
            'const tt=t;t.ch.onmessage=(e)=>{if(e.data&&e.data.operation==="viewerReady"){'
            'for(const k of [...tt.held.keys()].sort((a,b)=>a-b))tt.ch.postMessage(tt.held.get(k));}};}'
            f'const msg={{operation:"{op}",args:{args_js},seq:p.seq}};'
            f'if(!{keep_all})t.held.clear();t.held.set(p.seq,msg);t.ch.postMessage(msg);'
            '}catch(e){}'
        )

    def _send_incremental_update(self) -> None:
        """
        Send incremental state update to viewer (for add() operations).

        Called by: add() method when in live mode (_is_live=True)

        Behavior:
            - persistence=True: Creates NEW output cell using display()
            - persistence=False: Updates SAME mailbox cell using update_display()

        Data Sent:
            - NEW frames that haven't been sent yet (tracked via _sent_frame_count)
            - CHANGED metadata only (color, contacts, bonds, rotation, center)

        Frame Accumulation: YES - frames always append to trajectory

        Output Management:
            persistence=True:
                - Calls display(HTML(...))
                - Stores returned DisplayHandle in _latest_output_handle
                - Creates visible output cell in notebook
                - Each call creates a new cell

            persistence=False:
                - Calls handle.update() on _mailbox_handle
                - Updates the single "mailbox" cell
                - Ephemeral output (doesn't bloat notebook)

        JavaScript Handler: handleIncrementalStateUpdate()

        Flow:
            add() → _send_incremental_update() 
                ↓
                persistence=True? → display() → NEW cell → store handle
                persistence=False? → update_display() → SAME mailbox cell
                ↓
                JavaScript receives → appends frames to trajectory

        See Also:
            _send_replace_update(): For replace() operations
            handleIncrementalStateUpdate (core/mol.js): JavaScript handler
        """
        if not self._is_live:
            return

        viewer_id = self.config["viewer_id"]

        # Track new frames and changed metadata to send
        new_frames_by_object = {}
        changed_metadata_by_object = {}

        for obj in self.objects:
            obj_name = obj.get("name", "")
            if not obj_name:
                continue

            frames = obj.get("frames", [])
            total_frame_count = len(frames)

            # Determine which frames are new (not yet sent)
            frames_already_sent = self._sent_frame_count.get(obj_name, 0)

            if total_frame_count > frames_already_sent:
                # Extract only the new frames using slice
                new_frames = frames[frames_already_sent:]
                new_frames_by_object[obj_name] = new_frames

                # Update tracking: mark these frames as sent
                self._sent_frame_count[obj_name] = total_frame_count

            # Collect current metadata for this object
            current_metadata = self._object_metadata(obj)

            # Determine which metadata fields have changed.
            #
            # A FIELD THAT WENT AWAY IS A CHANGE TOO, and it was the one case
            # this could not express. current_metadata is built from the fields
            # that are NOT None, so a colour taken off, a contact list emptied
            # or an SSE override cleared simply stopped appearing - it was never
            # unequal to anything, never packed, and the viewer kept showing it
            # for the life of the session. The whole block was skipped outright
            # when the last field went, because `if current_metadata:` is false
            # for an empty dict, which is exactly the moment there is most to
            # say. Removals travel as an explicit None; the JS applier reads the
            # KEY rather than the value's truth, so null means clear and absent
            # means leave alone.
            previously_sent_metadata = self._sent_metadata.get(obj_name, {})
            changed_metadata_fields = {}

            for field_name, field_value in current_metadata.items():
                # Include if new or changed
                if field_name not in previously_sent_metadata or previously_sent_metadata[field_name] != field_value:
                    changed_metadata_fields[field_name] = field_value
            for field_name in previously_sent_metadata:
                if field_name not in current_metadata:
                    changed_metadata_fields[field_name] = None

            if changed_metadata_fields:
                changed_metadata_by_object[obj_name] = changed_metadata_fields
                # Update tracking: mark this metadata as sent (deep copy to avoid aliasing)
                self._sent_metadata[obj_name] = copy.deepcopy(current_metadata)

        # ...AND WHAT BELONGS TO THE VIEWER RATHER THAN TO AN OBJECT. The slab
        # is the camera's: it survives switching objects, so it cannot travel in
        # a map keyed by object name. `False` is the unsent marker because None
        # is a value clip can take - it is how the slab is turned off.
        viewer_block = None
        if self._clip != self._sent_clip:
            viewer_block = {"clip": self._clip}
            self._sent_clip = copy.deepcopy(self._clip)
        # `multi=True` IS A STANDING INSTRUCTION, not a list. It means every
        # object including the ones not added yet, so it is re-resolved here as
        # well as in _display_viewer - otherwise a viewer opened with the flag
        # showed the objects that existed at show() time and quietly stopped
        # accepting new ones. show_objects(names) clears the flag; the diff
        # below is what keeps this from emitting when nothing has changed.
        if self.config.get("multi"):
            self._shown_objects = [o["name"] for o in self.objects]
        if self._shown_objects != self._sent_shown_objects:
            viewer_block = viewer_block or {}
            viewer_block["shown_objects"] = self._shown_objects
            self._sent_shown_objects = copy.deepcopy(self._shown_objects)
        if self._focus != self._sent_focus:
            viewer_block = viewer_block or {}
            viewer_block["focus"] = self._focus
            self._sent_focus = copy.deepcopy(self._focus)
        if len(self._sidechains) > self._sent_sidechains:
            viewer_block = viewer_block or {}
            viewer_block["sidechains"] = self._sidechains[self._sent_sidechains:]
            self._sent_sidechains = len(self._sidechains)
        if self._slots != self._sent_slots:
            viewer_block = viewer_block or {}
            viewer_block["slots"] = self._slots
            self._sent_slots = copy.deepcopy(self._slots)
        if self._orient_request is not None:
            viewer_block = viewer_block or {}
            viewer_block["orient"] = self._orient_request
            self._orient_request = None
        if self._view_request is not None:
            viewer_block = viewer_block or {}
            viewer_block["view"] = self._view_request
            self._view_request = None
        plugin_block = self._plugin_delta()
        if plugin_block:
            viewer_block = viewer_block or {}
            viewer_block["plugins"] = plugin_block

        # Skip update if nothing new to send
        if (not new_frames_by_object and not changed_metadata_by_object
                and viewer_block is None):
            return

        # Increment sequence for delivery
        self._live_seq += 1
        payload = {
            "seq": self._live_seq,
            "frames": new_frames_by_object,
            "meta": changed_metadata_by_object,
            "viewer": viewer_block
        }

        # Every `<` escaped (valid inside a JSON string, the only place one can
        # be): a plugin payload is the caller's text and may hold `</script>`,
        # which would end the element this is inlined into.
        payload_json = json.dumps(payload, separators=(',', ':')).replace('<', '\\u003c')

        update_js = (
            f'(function(){{'
            f'const p={payload_json};'
            f'const f=p.frames||p.new_frames||{{}};'
            f'const m=p.meta||p.changed_meta||{{}};'
            f'const vw=p.viewer||null;'
            f'const vid="{viewer_id}";'
            # ...AND ANSWER A LATER ANNOUNCEMENT - see _live_post_js.
            + self._live_post_js(OP_INCREMENTAL_UPDATE, "[f,m,vw]") +
            f'if(window.py2dmol_viewers&&window.py2dmol_viewers[vid]){{window.py2dmol_viewers[vid].handleIncrementalStateUpdate(f,m,p.seq,vw);}}'
            f'}})();'
        )

        # Emit to output using helper
        html_script = f'<script style="display:none">{update_js}</script>'
        self._emit_to_output(html_script, payload_json=payload_json, update_last_add=False,
                             carries_frames=bool(new_frames_by_object))

    def _send_replace_update(self, object_name: str, frame_data: Dict[str, Any], meta: Dict[str, Any]) -> None:
        """
        Send replace-frame message to viewer (for replace() operations).

        Called by: replace() method when in live mode (_is_live=True)

        Behavior:
            persistence=True:
                - Updates LAST add() output cell using handle.update()
                - JavaScript replaces LAST frame only → builds trajectory
            
            persistence=False:
                - Updates mailbox cell using update_display()
                - JavaScript replaces ALL frames → streaming mode

        Args:
            object_name: Name of object to update
            frame_data: Frame data (coords, plddts, etc.)
            meta: Metadata (color, contacts, bonds, scatter_config)

        Payload includes:
            - 'persistence' flag sent to JavaScript
            - Determines replace behavior in handleReplaceFrame()

        Flow:
            replace() → _send_replace_update()
                ↓
                persistence=True? → handle.update() → update last cell
                persistence=False? → update_display() → update mailbox
                ↓
                JavaScript adapts behavior based on persistence flag

        See Also:
            _send_incremental_update(): For add() operations
            handleReplaceFrame (core/mol.js): JavaScript handler
        """
        if not self._is_live:
            return

        viewer_id = self.config["viewer_id"]

        # Increment sequence for delivery
        self._live_seq += 1
        payload = {
            "seq": self._live_seq,
            "frame": frame_data,
            "meta": meta or {},
            "object": object_name
        }

        payload_json = json.dumps(payload, separators=(',', ':')).replace('<', '\\u003c')

        update_js = (
            f'(function(){{'
            f'const p={payload_json};'
            f'const obj=p.object||"{object_name}";'
            f'const f=p.frame||{{}};'
            f'const m=p.meta||{{}};'
            f'const vid="{viewer_id}";'
            # ...and answers viewerReady the same way - see the note in
            # _send_incremental_update above.
            + self._live_post_js(OP_REPLACE_FRAME, "[f,m,obj]") +
            f'if(window.py2dmol_viewers&&window.py2dmol_viewers[vid]){{window.py2dmol_viewers[vid].handleReplaceFrame(f,m,obj,p.seq);}}'
            f'}})();'
        )

        # Emit to output using helper
        html_script = f'<script style="display:none">{update_js}</script>'
        self._emit_to_output(html_script, payload_json=payload_json, update_last_add=True)


    def _any_frame_has_map(self):
        """Does anything added so far carry a matrix the panel could draw?

        `maps` is the current spelling and `pae` the old one; a frame can
        carry either, and `mapsOfFrame` in the panel folds them together.
        Cheap: it stops at the first one rather than walking a trajectory.
        """
        for obj in self.objects:
            for frame in obj.get("frames", []):
                if frame.get("maps") or frame.get("pae") is not None:
                    return True
        return False

    def _display_viewer(self, static_data=None, include_libs=True):
        """
        Internal: Renders the viewer's HTML directly into a div.

        Args:
            static_data (list, optional):
                - A list of objects (for static 'show()' or hybrid modes).
            include_libs (bool, optional):
                - If True, includes the viewer library scripts (default).
                - If False, skips library injection (for grid cells that reuse libraries).

        Returns:
            str: The complete HTML string to be displayed.
        """
        html_template = _resource_text('viewer.html')

        viewer_id = self.config["viewer_id"]

        # 🔴 A MAP IN THE DATA IS THE ANSWER TO "DO YOU WANT THE PANEL".
        # Asking for `heatmap=True` up front is asking the caller to declare
        # something the frames already say: they added `maps=` or `paes=`, so
        # of course they want to see it. Settled HERE, at show(), because by
        # now every add() has happened and the config has not been written.
        #
        # It arrives as a TAB rather than beside the structure, which is what
        # makes it safe to decide for the caller: a tab shares the box they
        # already asked for, where a second box would double a width they
        # chose - and in Colab the output frame is measured before any script
        # runs, so a viewer that grows after the fact cannot get the room.
        # An explicit heatmap=True/False or slots= still wins; this only
        # speaks when the caller said nothing.
        if not getattr(self, "_heatmap_asked", False) and self._any_frame_has_map():
            self.config.setdefault("heatmap", {})["enabled"] = True
            if not getattr(self, "_slots_asked", False) and self._slots is None:
                self._slots = {"views": [], "count": 1}

        # ...AND THE SLAB, WHICH IS THE VIEWER'S. It rides in the config rather
        # than in the object payload because it belongs to the camera and
        # survives switching objects. normalizeConfig carries an unknown
        # top-level key through untouched, which is what makes this the cheap
        # route; the live path sends it separately, as `viewer` beside `frames`
        # and `meta`. Set here rather than in clip() so that clip() before
        # show() and clip() after both arrive.
        if self._clip is not None:
            self.config["clip"] = self._clip
        else:
            self.config.pop("clip", None)
        self._sent_clip = copy.deepcopy(self._clip)

        # ...AND THE SAME TWO KEYS BESIDE IT. `multi=True` is resolved here
        # rather than in __init__ because the objects it names do not exist
        # until something has been added.
        if self.config.get("multi") and self.objects:
            self._shown_objects = [o["name"] for o in self.objects]
        if self._shown_objects is not None:
            self.config["shown_objects"] = list(self._shown_objects)
        else:
            self.config.pop("shown_objects", None)
        self._sent_shown_objects = copy.deepcopy(self._shown_objects)
        if self._focus is not None:
            self.config["focus"] = self._focus
        else:
            self.config.pop("focus", None)
        self._sent_focus = copy.deepcopy(self._focus)
        if self._sidechains:
            self.config["sidechains"] = copy.deepcopy(self._sidechains)
        else:
            self.config.pop("sidechains", None)
        self._sent_sidechains = len(self._sidechains)
        if self._slots is not None:
            self.config["slots"] = copy.deepcopy(self._slots)
        else:
            self.config.pop("slots", None)
        self._sent_slots = copy.deepcopy(self._slots)
        if self._orient_request is not None:
            # ...AND A STATIC VIEWER ALWAYS JUMPS. It has only just appeared,
            # and a cell that opens mid-flight reads as a bug.
            self.config["orient"] = dict(self._orient_request, animate=False)
            self._orient_request = None
        else:
            self.config.pop("orient", None)
        if self._view_request is not None:
            self.config["view"] = copy.deepcopy(self._view_request)
            self._view_request = None
        else:
            self.config.pop("view", None)

        # Setup viewer config - store per viewer to avoid global overwrites
        # Initialize the configs object if it doesn't exist
        config_script = f"""<script>
window.py2dmol_configs = window.py2dmol_configs || {{}};
window.py2dmol_configs['{viewer_id}'] = {json.dumps(self.config)};
</script>"""

        data_script = ""

        if static_data and isinstance(static_data, list):
            serialized_objects = []
            for py_obj in static_data:
                # Skip objects with no frames AND no metadata
                if not py_obj.get("frames") and not any(
                    py_obj.get(key) for key in ["scatter_config", "contacts", "bonds", "color", "sse", "pairs", "opacity", "rotation_matrix", "center"]
                ):
                    continue

                light_frames = []
                # WHAT THE PREVIOUS FRAME SENT, so an unchanged field can be
                # left out. One dict rather than ten prev_* locals.
                prev = {}

                for frame_idx, frame in enumerate(py_obj.get("frames", [])):
                    # Skip frames without coords (they're invalid)
                    if "coords" not in frame or not frame["coords"]:
                        continue

                    light_frame = {"coords": frame["coords"]}
                    if frame.get("name") is not None:
                        light_frame["name"] = frame["name"]

                    # ONE LIST, WALKED - see FRAME_INHERITED above. This was ten
                    # copies of the same six lines, one per field, and the cost
                    # of that shape was not the lines: a field simply left out
                    # of the run is a field that never reaches the browser, and
                    # three were. `align` and `allow_reflection` were missing
                    # for as long as the browser has done the fitting, so a
                    # trajectory loaded with add() then show() never superposed;
                    # and the JS side of this same rebuild had lost the two
                    # per-atom columns, which killed element colouring in every
                    # notebook. Adding a field is adding a name to the tuple now,
                    # and tests/config.js checks the two sides still agree.
                    for key in FRAME_INHERITED:
                        cur = frame.get(key)
                        if frame_idx == 0 or cur != prev.get(key):
                            # plddts travels even as None: that is the
                            # difference between "no confidence values" and
                            # "the same ones as the frame before".
                            if cur is not None or key in FRAME_SEND_NONE:
                                light_frame[key] = cur
                            prev[key] = cur

                    # ...and the ones that ride whenever they are set, because
                    # they belong to the frame rather than to the run of them.
                    for key in FRAME_ALWAYS:
                        val = frame.get(key)
                        if val is not None and val is not False:
                            light_frame[key] = val

                    light_frames.append(light_frame)

                # Create object serialization - even if no frames, we may have metadata
                obj_to_serialize = {"name": py_obj.get("name"), "frames": light_frames}
                
                # For objects with frames, get chains/position_types from first frame
                if light_frames:
                    first_frame = light_frames[0]
                    if "chains" in first_frame and first_frame["chains"] is not None:
                        obj_to_serialize["chains"] = first_frame["chains"]
                    if "position_types" in first_frame and first_frame["position_types"] is not None:
                        obj_to_serialize["position_types"] = first_frame["position_types"]

                # Add rotation_matrix and center if they exist (for viewing orientation)
                if "rotation_matrix" in py_obj and py_obj["rotation_matrix"] is not None:
                    obj_to_serialize["rotation_matrix"] = py_obj["rotation_matrix"]
                if "center" in py_obj and py_obj["center"] is not None:
                    obj_to_serialize["center"] = py_obj["center"]

                # Add contacts if they exist
                if "contacts" in py_obj and py_obj["contacts"] is not None and len(py_obj["contacts"]) > 0:
                    obj_to_serialize["contacts"] = py_obj["contacts"]

                # Add bonds if they exist
                if "bonds" in py_obj and py_obj["bonds"] is not None and len(py_obj["bonds"]) > 0:
                    obj_to_serialize["bonds"] = py_obj["bonds"]

                # Add color overrides if they exist
                if "color" in py_obj and py_obj["color"] is not None:
                    obj_to_serialize["color"] = py_obj["color"]

                # ... and secondary-structure overrides (set_ss), which travel
                # with the object for the same reason colour does: both are keyed
                # by position index and only mean anything against this object.
                if py_obj.get("sse"):
                    obj_to_serialize["sse"] = {
                        str(k): v for k, v in py_obj["sse"].items()
                    }
                if py_obj.get("pairs"):
                    obj_to_serialize["pairs"] = {
                        str(k): v for k, v in py_obj["pairs"].items()
                    }
                if py_obj.get("opacity"):
                    obj_to_serialize["opacity"] = {
                        str(k): v for k, v in py_obj["opacity"].items()
                    }

                # ...and the frame policy, which is not keyed by position but
                # still belongs to the object - see set_frame_policy. This
                # payload is built field by field, so a key it does not name is
                # a key it throws away: the same fault that dropped `align`.
                if py_obj.get("frame_policy"):
                    obj_to_serialize["frame_policy"] = py_obj["frame_policy"]

                # Add scatter_config if it exists
                if "scatter_config" in py_obj and py_obj["scatter_config"] is not None:
                    obj_to_serialize["scatter_config"] = py_obj["scatter_config"]

                serialized_objects.append(obj_to_serialize)

            # COMPACT SEPARATORS. json.dumps writes ", " and ": " by default,
            # and this is a megabyte of numbers written into an .ipynb - one
            # space per array element, paid again for every viewer in the
            # document. Nothing reads it, and 17% of the demo notebook was
            # those spaces.
            data_json = json.dumps(serialized_objects, separators=(',', ':'))

            # Use viewer_id-specific namespace to avoid conflicts
            data_script = f'''<script id="static-data-{viewer_id}">
          window.py2dmol_staticData = window.py2dmol_staticData || {{}};
          window.py2dmol_staticData['{viewer_id}'] = {data_json};
        </script>'''
        else:
            # Pure Dynamic mode: inject empty data, will be populated by messages
            data_script = f'''<script id="protein-data-{viewer_id}">
          window.py2dmol_proteinData = window.py2dmol_proteinData || {{}};
          window.py2dmol_proteinData['{viewer_id}'] = {{ "coords": [], "plddts": [], "chains": [], "position_types": [], "pae": null }};
        </script>'''

        # ...AND THE PLUGINS' PAYLOADS, a sibling of py2dmol_configs, read by the
        # registry in src/parts/plugins.js. Written ONLY when the viewer has
        # any: a viewer without a plugin emits the same bytes it always did.
        # Every `<` is escaped (valid in a JSON string, and the only place one
        # can be), so nothing in a payload can end or open anything in the
        # script element it sits in.
        plugin_script = ""
        if self._plugins:
            pj = json.dumps(self._plugins, separators=(',', ':')).replace('<', '\\u003c')
            plugin_script = (
                "<script>window.py2dmol_plugins = window.py2dmol_plugins || {};\n"
                "window.py2dmol_plugins['" + viewer_id + "'] = " + pj + ";</script>")

        # Build injection scripts for config and data
        injection_scripts = config_script + "\n" + data_script
        if plugin_script:
            injection_scripts += "\n" + plugin_script

        # Inject config and data into the raw HTML template
        final_html = html_template.replace("<!-- DATA_INJECTION_POINT -->", injection_scripts)

        # ...AND THE CANVAS BOX, IN THE MARKUP. The stylesheet says 600x600 and
        # parts/viewport.js corrects it - so the page is the wrong height until
        # a script runs. Colab inserts output HTML with innerHTML, which never
        # executes a script, and sizes the output iframe from what it measures
        # in that window: a 2x2 grid of 300px viewers is 1,220px of unsized
        # markup, and the frame kept ~1,000px around a 644px page. That is the
        # white space under a grid, and it is gone on reopen because the
        # measurement happens again after the scripts have run.
        #
        # An INLINE STYLE, not a per-viewer rule: ids repeat when a page holds
        # several viewers, so a `#canvasContainer {...}` block would apply to
        # all of them. This is also what viewport.js writes, so the two agree.
        size = self.config.get("display", {}).get("size") or [400, 400]
        token = "data-py2dmol-canvas-size"
        if token not in final_html:
            raise RuntimeError(
                "viewer.html has no " + token + " on #canvasContainer - without"
                " it the canvas box is the stylesheet's 600x600 until a script"
                " runs, which is what Colab measures when it sizes the output"
                " frame")
        final_html = final_html.replace(
            token, 'style="width:{}px;height:{}px"'.format(
                int(size[0]), int(size[1])))

        # Standard div approach
        container_html = f"""
        <div id="{viewer_id}" style="position: relative; display: inline-block; line-height: 0;">
            {final_html}
        </div>
        <script>
            (function() {{
                const container = document.getElementById("{viewer_id}");

                function init() {{
                    if (container && typeof initializePy2DmolViewer === 'function') {{
                        initializePy2DmolViewer(container, '{viewer_id}');
                    }} else {{
                        console.error("py2dmol: Failed to initialize viewer (container or function missing).");
                    }}
                }}

                if (typeof initializePy2DmolViewer === 'function') {{
                    init();
                }} else {{
                    // NOTHING DISPATCHES py2dmol_lib_loaded - not one line in
                    // the tree - so this branch was a blank cell and silence.
                    // It has never been reached, because the bundle above is
                    // prepended synchronously and the branch above always
                    // wins; a fallback that only runs when something has
                    // already gone wrong is exactly the one that must not fail
                    // quietly. Poll, briefly, and then SAY SO.
                    var tries = 0;
                    var t = setInterval(function () {{
                        if (typeof initializePy2DmolViewer === 'function') {{
                            clearInterval(t); init();
                        }} else if (++tries > 100) {{
                            clearInterval(t);
                            // SAY IT WHERE IT CAN BE SEEN. An empty box is
                            // indistinguishable from a structure that failed to
                            // parse, and the likely cause is specific and
                            // fixable: the cell that carries the library was
                            // cleared or removed, so nothing on the page has
                            // it to lend. Naming a flag here would be worse
                            // than saying nothing - there is not one.
                            var msg = "py2Dmol: the viewer library never"
                                + " loaded. Re-run the first cell in this"
                                + " notebook that created a viewer - it is the"
                                + " one carrying the library, and the others"
                                + " borrow it from there.";
                            console.error(msg);
                            if (container) {{
                                var p = document.createElement('div');
                                p.style.cssText = 'padding:8px;font:12px/1.5'
                                    + ' ui-monospace,Menlo,monospace;color:#a11;'
                                    + 'border:1px solid #e0b4b4;border-radius:6px;'
                                    + 'background:#fdf4f4';
                                p.textContent = msg;
                                container.appendChild(p);
                            }}
                        }}
                    }}, 20);
                }}
            }})();
        </script>
        """ # Inject JS: always use inline package scripts (offline mode)
        # ...AND THE PLUGINS' OWN JAVASCRIPT, one <script> for each plugin this
        # viewer carries a payload for, in every bundle mode. It is written
        # BEFORE the library below is prepended, so on the page it comes after
        # an inline library and before nothing - and the borrowed library of a
        # later notebook cell arrives after it. Either order works: see
        # register_plugin for the boilerplate a plugin uses to not care.
        # register_plugin refused `</script` and `<!--`, so the source is
        # inlined verbatim.
        for _pname in self._plugins:
            if _pname in _PLUGIN_SOURCES:
                container_html = ('<script data-py2dmol-plugin="' + _pname + '">'
                                  + _PLUGIN_SOURCES[_pname][0] + '</script>\n'
                                  + container_html)
        # the page now holds every payload and every source written above
        self._sent_plugins = copy.deepcopy(self._plugins)
        self._sent_plugin_sources = {n: _PLUGIN_SOURCES[n][0] for n in self._plugins
                                     if n in _PLUGIN_SOURCES}
        # Only include library scripts if requested (grid optimization)
        if include_libs:
            # ONE BUNDLE, NOT FIFTEEN SCRIPTS.
            #
            # The renderer is split across a dozen source files so it can be
            # read; a notebook cell should not pay for that. tools/bundle.py
            # concatenates the 'notebook' target in load order and minifies it
            # once, which also retires the whole prepend-order hazard - inside a
            # bundle the order is fixed at build time and cannot be got wrong by
            # adding a read in the wrong place.
            #
            # What is in it: the renderer core and its parts, the cartoon
            # geometry, BOTH painters, and the PAE and scatter panels.
            #
            # There were three notebook builds - GPU, 2D, and a tube-only one
            # without the cartoon geometry - because this library is inlined
            # into the .ipynb once per show() cell, so every kilobyte was paid
            # again for every viewer. Sharing pays it once for the document
            # instead, which removes the reason for all three.
            #
            # The second painter costs 26 KB and gives back everything that was
            # traded for it: `gpu` is a runtime setting again rather than a
            # choice of file (see useGPU in core/mol.js, which takes
            # config.rendering.gpu when BOTH painters are present), a machine
            # with no WebGL2 has something to fall back on, and the cartoon can
            # export a vector - which needs the 2D painter, because a raster
            # has none to give.
            bundle = _EXPORT_BUNDLE
            # SHARE IT, IF ASKED, AND IF SOMEONE ELSE ALREADY CARRIES IT.
            #
            # The first viewer of a session writes the library and offers it on
            # a channel; every later one writes a two-line request instead. The
            # bootstrap below already waits for initializePy2DmolViewer to
            # appear before it starts, so a borrower needs nothing more than to
            # make it appear.
            global _LENT_BUNDLE
            # THE ASK IS A CONFIRMATION, NEVER A VETO. A True lets a FRESH
            # KERNEL borrow from a page that still has a lender, which this
            # process cannot know on its own; anything else falls back to what
            # this kernel wrote, which involves no browser and cannot fail
            # quietly. A False is indistinguishable from a question that never
            # arrived, and believing one is how this shipped writing the
            # library into every cell - see CLAUDE.md, which tells the story,
            # and tests/config.js, which fails if the shape comes back.
            #
            # ...UNDER A KEY THAT INCLUDES THE BUNDLE'S CONTENT, so a cell can
            # only borrow a library that matches the payload it is writing -
            # see _share_key.
            share_key = _share_key(bundle)
            global _LENT_WHERE
            seen = _lender_on_page(share_key) if self._share_library else None
            # ...AND NOT FROM AN OUTPUT THIS EXECUTION IS ABOUT TO REPLACE.
            # See _LENT_WHERE: same cell, later run, so the lend is on its way
            # out and borrowing from it leaves the page with no library at all.
            here = _cell_identity()
            overwriting = (_LENT_WHERE is not None and here is not None
                           and here[0] == _LENT_WHERE[0]
                           and here[1] != _LENT_WHERE[1])
            can_borrow = ((seen is True) or (_LENT_BUNDLE == share_key)) \
                and not overwriting
            if self._share_library and can_borrow:
                container_html = _borrow_js(share_key) + container_html
            elif self._share_library:
                _LENT_BUNDLE = share_key
                _LENT_WHERE = here
                # AS A JSON STRING, NOT AS SCRIPT TEXT. The lender has to hand
                # the source on, and reading it back out of its own <script>
                # element does not work: the bundle contains the text "<script"
                # once, which puts the HTML parser into script data double
                # escaped, and the element then reads back as 196 KB of 429 -
                # an eval that fails with a SyntaxError saying nothing about
                # why. Escaping that one sequence inside the JSON literal
                # removes the hazard for a handful of bytes.
                src = json.dumps(_resource_text(bundle))
                for bad in ('<script', '</script', '<!--'):
                    src = src.replace(bad, bad.replace('<', '\\u003c'))
                container_html = (
                    '<script>window.__py2dmolLib=' + src + ';'
                    '(0,eval)(window.__py2dmolLib);' + _lend_js(share_key)
                    + '</script>\n' + container_html)
            else:
                container_html = (f'<script>{_resource_text(bundle)}</script>\n'
                                  + container_html)

        return container_html

    def _display_html(self, html_string):
        """Displays the HTML simply, without widgets."""
        # We no longer use ipywidgets, just display directly.
        # The .show() method will now print a *new* cell.
        display(HTML(html_string))

    def clear(self):
        """Clears all objects and frames from the viewer."""
        # Clear python data
        self.objects = []
        self._current_object_data = None

        # Reset python state
        # Note: We don't send a message to the viewer because:
        # 1. self.objects is already cleared above
        # 2. _is_live is set to False below
        # 3. The viewer will continue showing its current content until show() is called again
        self._coords = None
        self._center = None
        self._align = True
        self._allow_reflection = False
        self._plddts = None
        self._chains = None
        self._position_types = None
        self._pae = None
        self._maps = None
        self._scatter = None
        self._position_names = None
        self._position_residue_numbers = None
        self._position_elements = None
        self._sidechain_atoms = None
        self._plugins = {}
        self._sent_plugins = {}
        self._sent_plugin_sources = {}
        self._view_request = None
        self._is_live = False

        # Reset incremental update tracking
        self._sent_frame_count = {}
        self._sent_metadata = {}

    def _parse_contact_color(self, color_str):
        """
        Parse color string to RGB dict.
        Supports color names, hex codes, and rgba format.
        
        Args:
            color_str (str): Color string (name, hex, or rgba)
            
        Returns:
            dict or None: {"r": int, "g": int, "b": int} or None if invalid
        """
        if not color_str or not isinstance(color_str, str):
            return None
        
        color_lower = color_str.lower().strip()
        
        # Common color names
        color_names = {
            'red': {'r': 255, 'g': 0, 'b': 0},
            'green': {'r': 0, 'g': 255, 'b': 0},
            'blue': {'r': 0, 'g': 0, 'b': 255},
            'yellow': {'r': 255, 'g': 255, 'b': 0},
            'orange': {'r': 255, 'g': 165, 'b': 0},
            'purple': {'r': 128, 'g': 0, 'b': 128},
            'cyan': {'r': 0, 'g': 255, 'b': 255},
            'magenta': {'r': 255, 'g': 0, 'b': 255},
            'pink': {'r': 255, 'g': 192, 'b': 203},
            'brown': {'r': 165, 'g': 42, 'b': 42},
            'black': {'r': 0, 'g': 0, 'b': 0},
            'white': {'r': 255, 'g': 255, 'b': 255},
            'gray': {'r': 128, 'g': 128, 'b': 128},
            'grey': {'r': 128, 'g': 128, 'b': 128}
        }
        
        if color_lower in color_names:
            return color_names[color_lower]
        
        # Hex color (#ff0000 or ff0000)
        if color_str.startswith('#') or (len(color_str) == 6 and all(c in '0123456789abcdefABCDEF' for c in color_str)):
            hex_str = color_str[1:] if color_str.startswith('#') else color_str
            if len(hex_str) == 6:
                try:
                    r = int(hex_str[0:2], 16)
                    g = int(hex_str[2:4], 16)
                    b = int(hex_str[4:6], 16)
                    return {'r': r, 'g': g, 'b': b}
                except ValueError:
                    return None
        
        # RGBA format: rgba(255, 0, 0, 0.8) or rgb(255, 0, 0)
        rgba_match = re.match(r'rgba?\((\d+),\s*(\d+),\s*(\d+)(?:,\s*[\d.]+)?\)', color_str)
        if rgba_match:
            try:
                r = int(rgba_match.group(1))
                g = int(rgba_match.group(2))
                b = int(rgba_match.group(3))
                return {'r': r, 'g': g, 'b': b}
            except (ValueError, IndexError):
                return None
        
        return None

    def _parse_contacts_file(self, filepath):
        """
        Parse .cst contact file.
        
        Args:
            filepath (str): Path to .cst file
            
        Returns:
            list: List of contact arrays
        """
        contacts = []
        try:
            with open(filepath, 'r') as f:
                lines = f.readlines()
            
            for line in lines:
                trimmed = line.strip()
                # Skip empty lines and comment lines (starting with #)
                if not trimmed or trimmed.startswith('#'):
                    continue
                
                parts = trimmed.split()
                
                # Position indices format: "10 50 1.0" or "10 50 1.0 red" (weight is required)
                if len(parts) >= 3:
                    try:
                        idx1 = int(parts[0])
                        idx2 = int(parts[1])
                        weight = float(parts[2])
                        
                        if weight > 0:
                            contact = [idx1, idx2, weight]
                            # Optional color (4th part and beyond)
                            if len(parts) >= 4:
                                color_str = ' '.join(parts[3:])  # Join in case color has spaces
                                color = self._parse_contact_color(color_str)
                                if color:
                                    contact.append(color)
                            contacts.append(contact)
                            continue
                    except (ValueError, IndexError):
                        pass
                
                # Chain + residue format: "A 10 B 50 0.5" or "A 10 B 50 0.5 yellow" (weight is required)
                if len(parts) >= 5:
                    try:
                        chain1 = parts[0]
                        res1 = int(parts[1])
                        chain2 = parts[2]
                        res2 = int(parts[3])
                        weight = float(parts[4])
                        
                        if weight > 0:
                            contact = [chain1, res1, chain2, res2, weight]
                            # Optional color (6th part and beyond)
                            if len(parts) >= 6:
                                color_str = ' '.join(parts[5:])  # Join in case color has spaces
                                color = self._parse_contact_color(color_str)
                                if color:
                                    contact.append(color)
                            contacts.append(contact)
                    except (ValueError, IndexError):
                        pass
        except Exception as e:
            print(f"Error parsing contacts file '{filepath}': {e}")
            return []
        
        return contacts

    # WHERE THE COLOUR SITS DEPENDS ON THE FORM, and this is the one table
    # that says so. A contact is written three ways, and each puts its weight
    # and its colour in a different slot:
    #
    #   [idx1, idx2, weight, color?]                          indices
    #   [chain1, res1, chain2, res2, weight, color?]          chain + residue
    #   [{...}, {...}, weight, color?]                        addresses
    #
    # src/core/mol.js's _resolveContactToIndices reads exactly these, and it
    # takes a colour only as an OBJECT - a string there is dropped without a
    # word. So the string has to be parsed here, at the slot the form names.

    def _contact_form(self, contact):
        """(the colour's index, the two ends) for a contact, or None.

        The ends come back as whatever was written - numbers, chain/residue
        pairs, or address dicts - because the only thing asked of them here is
        whether the two are the SAME, which needs no structure to answer.
        """
        if not isinstance(contact, (list, tuple)) or len(contact) < 3:
            return None
        if isinstance(contact[0], str) and len(contact) >= 5:
            return 5, ((contact[0], contact[1]), (contact[2], contact[3]))
        return 3, (contact[0], contact[1])

    def _process_contacts(self, contacts):
        """
        Process contacts input (filepath string or list of lists).

        Args:
            contacts: Either a filepath (str) or list of contact arrays

        Returns:
            list: List of contact arrays, or None if invalid
        """
        if contacts is None:
            return None

        if isinstance(contacts, str):
            # Filepath - parse it
            return self._parse_contacts_file(contacts)
        elif isinstance(contacts, list):
            validated = []
            for contact in contacts:
                form = self._contact_form(contact)
                if form is None:
                    print(f"Warning: Skipping invalid contact: {contact}")
                    continue
                slot, (end1, end2) = form
                # 🔴 A CONTACT FROM A RESIDUE TO ITSELF DRAWS NOTHING, and said
                # nothing about it. src/core/mol.js refuses `idx1 === idx2`
                # outright - a contact is a line between two points and there is
                # no line here - so the record was carried all the way into the
                # payload and dropped at the far end, invisibly. Reported by
                # someone who tried every weight from 0.3 to 3.6 looking for the
                # sphere they had been told it drew. It is refused here instead,
                # by name, with the call that does what they wanted.
                if end1 == end2:
                    print(f"Warning: contact {contact} joins a position to"
                          " itself, which draws nothing - a contact is a line"
                          " between two points. To colour one residue, use"
                          ' add_pdb(..., color={"position": {index: "#hex"}})'
                          " or set_color(color, position=index).")
                    continue
                contact = list(contact)
                # ...AND A NAMED COLOUR IS PARSED IN EVERY FORM, which it was
                # not. The .cst file parser turns "A 10 B 50 0.5 yellow" into a
                # dict; the same contact written as a list kept the string,
                # because this looked for a colour at index 3 whatever the form
                # - which is the chain+residue form's SECOND RESIDUE NUMBER.
                # The renderer takes a colour only as an object, so the list
                # spelling of a file that worked came out uncoloured.
                if len(contact) > slot and isinstance(contact[slot], str):
                    parsed = self._parse_contact_color(contact[slot])
                    if parsed:
                        contact[slot] = parsed
                    else:
                        print(f"Warning: contact colour {contact[slot]!r} was not"
                              " understood - drawing it in the default colour.")
                        contact = contact[:slot]
                validated.append(contact)
            return validated if validated else None
        else:
            print(f"Error: contacts must be a filepath (str) or list of lists, got {type(contacts)}")
            return None

    def _parse_scatter_csv(self, filepath):
        """
        Parse a CSV file containing scatter plot data.

        Expected format:
        - First row: header with 2 columns (xlabel, ylabel)
        - Subsequent rows: x,y numeric data pairs

        Args:
            filepath (str): Path to CSV file

        Returns:
            dict: {"data": [[x1, y1], [x2, y2], ...], "xlabel": str, "ylabel": str}
                  or None if parsing fails
        """
        try:
            with open(filepath, 'r') as f:
                lines = f.readlines()

            if len(lines) < 2:
                print(f"Error: CSV file '{filepath}' must have at least a header row and one data row")
                return None

            # Parse header (first row)
            header = [h.strip() for h in lines[0].strip().split(',')]
            if len(header) < 2:
                print(f"Error: CSV file '{filepath}' must have at least 2 columns")
                return None

            xlabel = header[0]
            ylabel = header[1]

            # Parse data rows
            scatter_data = []
            for i, line in enumerate(lines[1:], start=2):
                line = line.strip()
                if not line:  # Skip empty lines
                    continue

                values = [v.strip() for v in line.split(',')]
                if len(values) < 2:
                    print(f"Warning: Skipping row {i} in '{filepath}' (insufficient columns)")
                    continue

                try:
                    x = float(values[0])
                    y = float(values[1])
                    scatter_data.append([x, y])
                except (ValueError, TypeError):
                    print(f"Warning: Skipping row {i} in '{filepath}' (non-numeric values)")
                    continue

            if len(scatter_data) == 0:
                print(f"Error: No valid data points found in CSV file '{filepath}'")
                return None

            return {
                "data": scatter_data,
                "xlabel": xlabel,
                "ylabel": ylabel
            }

        except Exception as e:
            print(f"Error parsing scatter CSV file '{filepath}': {e}")
            return None

    def _process_scatter(self, scatter):
        """
        Process scatter input (filepath string or list/array of points).

        Args:
            scatter: Either:
                - String: filepath to CSV file (returns dict with data, xlabel, ylabel)
                - List/array: [[x1, y1], [x2, y2], ...] or [(x1, y1), (x2, y2), ...]
                  (returns list format)

        Returns:
            dict: {"data": [[x1, y1], ...], "xlabel": str, "ylabel": str} if CSV
            list: [[x1, y1], ...] if list input
            None if invalid
        """
        if scatter is None:
            return None

        if isinstance(scatter, str):
            # Filepath - parse CSV
            return self._parse_scatter_csv(scatter)
        elif isinstance(scatter, (list, tuple, np.ndarray)):
            # List/array of points - validate format
            validated = []
            for i, point in enumerate(scatter):
                if isinstance(point, (list, tuple)) and len(point) >= 2:
                    try:
                        x = float(point[0])
                        y = float(point[1])
                        validated.append([x, y])
                    except (ValueError, TypeError):
                        print(f"Warning: Skipping invalid scatter point at index {i}: {point}")
                elif isinstance(point, np.ndarray) and point.shape == (2,):
                    try:
                        x = float(point[0])
                        y = float(point[1])
                        validated.append([x, y])
                    except (ValueError, TypeError):
                        print(f"Warning: Skipping invalid scatter point at index {i}: {point}")
                else:
                    print(f"Warning: Skipping invalid scatter point at index {i}: {point} (must be [x, y] pair)")

            if len(validated) == 0:
                print(f"Error: No valid scatter points found in provided data")
                return None

            return validated
        else:
            print(f"Error: scatter must be a filepath (str) or list/array of [x, y] points, got {type(scatter)}")
            return None

    def _process_bonds(self, bonds):
        """
        Process bonds input (list of bond pairs).

        Args:
            bonds: List of bond arrays, where each bond is [idx1, idx2]

        Returns:
            list: List of validated bond pairs [[idx1, idx2], ...], or None if invalid
        """
        if bonds is None:
            return None

        if not isinstance(bonds, list):
            print(f"Error: bonds must be a list of [idx1, idx2] pairs, got {type(bonds)}")
            return None

        # Validate and process bonds
        validated_bonds = []
        for bond in bonds:
            if isinstance(bond, (list, tuple)) and len(bond) >= 2:
                try:
                    idx1, idx2 = int(bond[0]), int(bond[1])
                    # Validate indices
                    if idx1 >= 0 and idx2 >= 0 and idx1 != idx2:
                        validated_bonds.append([idx1, idx2])
                    else:
                        print(f"Warning: Skipping invalid bond {bond} (indices must be non-negative and distinct)")
                except (ValueError, TypeError):
                    print(f"Warning: Skipping invalid bond {bond} (indices must be integers)")
            else:
                print(f"Warning: Skipping invalid bond format {bond} (expected [idx1, idx2])")

        return validated_bonds if validated_bonds else None

    def new_obj(self, name=None, scatter_config=None):
        """Starts a new object for subsequent 'add' calls.

        Args:
            name (str, optional): Object name; defaults to incremental index.
            scatter_config (dict, optional): Per-object scatter settings (xlabel, ylabel, xlim, ylim).
        """

        # This is a new object, reset the alignment reference
        self._coords = None
        self._center = None
        self._align = True
        self._allow_reflection = False
        self._plddts = None
        self._chains = None
        self._position_types = None
        self._pae = None
        self._maps = None
        self._scatter = None
        self._position_names = None
        self._position_residue_numbers = None
        self._position_elements = None
        self._sidechain_atoms = None

        if name is None:
            name = f"{len(self.objects)}"
            
        # Always update the python-side data
        self._current_object_data = [] # List to hold frames
        self.objects.append({
            "name": name,
            "frames": self._current_object_data,
            "name": name,
            "frames": self._current_object_data,
            "contacts": None,  # Initialize contacts as None
            "bonds": None,     # Initialize bonds as None
            "color": None,     # Initialize color overrides as None
            "scatter_config": scatter_config  # Initialize per-object scatter configuration
        })
        
        # Send message *only if* in dynamic/hybrid mode and already displayed
        if self._is_live:
            self._send_incremental_update()
    
    def add(self, coords, plddts=None, chains=None, position_types=None, pae=None, scatter=None,
            name=None, align=True, position_names=None, residue_numbers=None, atom_types=None, contacts=None, bonds=None, color=None, scatter_config=None, allow_reflection=False, position_elements=None, sidechain_atoms=None, maps=None):
        """
        Adds a new *frame* of data to the viewer.

        Behavior depends on when .show() is called.

        Args:
            coords (np.array): Nx3 array of coordinates.
                               Also supports batched input with shape (batch, N, 3).
            plddts (np.array, optional): N-length array of pLDDT scores.
            chains (list, optional): N-length list of chain identifiers.
            position_types (list, optional): N-length list of position types ('P', 'D', 'R', 'L').
            pae (np.array, optional): LxL PAE matrix.
            maps (dict, optional): more LxL matrices over the same residues,
                by name - `{"contact": p}` - drawn in the same panel, which
                grows a tab strip when there is more than one. The selection
                is unchanged: a box dragged on any of them is the same range
                of residues.

                A bare matrix takes the built-in scale for its name - `pae`
                is 0-31.875 A blue to red, `contact` is 0-1 white to indigo,
                and anything else is read as a probability and drawn in grey.
                A map can say all of it itself instead, and what it says wins:

                    maps={"contact": {"data": m,
                                      "vmin": 0, "vmax": 1,
                                      "colors": ["#ffffff", "#253494"],
                                      "xlabel": "Residue"}}

                `vmin`/`vmax` are the value bounds the bytes are encoded
                against (matplotlib's names, for matplotlib's reason).
                `colors` is a list of stops, evenly spaced or each given a
                position - `[[0, "#00f"], [0.5, "#fff"], [1, "#f00"]]`.
                The map's NAME on its tab is its key - `pae` and `contact`
                are shown as "PAE" and "Contact" and anything else as itself,
                so name the key what you want to read. The tab is always
                shown, so a lone map is named too.
                `xlabel`/`ylabel` caption the axes;
                `pae` defaults to "Scored position" / "Aligned position",
                which is what its two indices mean, and everything else has
                no caption unless you give it one.

                `maps={"pae": {...}}` is a full entry and beats `pae=m`,
                which is the plain door with no styling.
            scatter (list/tuple/dict, optional): Scatter plot data point for this frame.
                   Accepts: [x, y], (x, y), or {"x": x, "y": y}
            name (str, optional): Name for the object. If a different name is provided than the current object, a new object is created.
            align (bool, optional): If True, aligns subsequent frames to the first frame.
                                   Best-view rotation is ALWAYS computed for first frame. Defaults to True.
            allow_reflection (bool, optional): If True, allows mirroring during alignment (may flip chirality). Defaults to False.
            position_names (list, optional): N-length list of position names.
            residue_numbers (list, optional): N-length list of PDB residue sequence numbers (resSeq).
                                              One per position. For ligands, multiple positions may share the same residue number.
            atom_types (list, optional): Backward compatibility alias for position_types (deprecated).
            contacts: Optional contact restraints. Can be a filepath (str) or list of contact arrays.
            bonds (list, optional): List of bonds. Each bond is [atom_idx1,
                atom_idx2]. Given, they are what is drawn. Absent, a ligand's
                bonds are DERIVED from distance - see position_elements.
            position_elements (list, optional): N-length list of chemical
                elements ('C', 'N', 'O', 'S', 'FE', ...). Two things read them:
                atoms are coloured by element, and a ligand's bonds are judged
                per PAIR of elements - S-S out to 2.4 A, C-O to 1.65, C-I to
                2.4 - rather than by one distance for everything. Without them
                every pair uses `cutoffs["ligand_bond"]`, 2.0 A, which misses a
                disulfide at 2.05 and joins an O...O contact at 1.9. Only
                ligand atoms and drawn side chains have an element to read.
            color: Frame-level color. Can be:
                   - String (mode): "chain", "plddt", "rainbow", "auto", "entropy", "deepmind"
                   - String (literal): "red", "#ff0000", etc.
                   - Dict (advanced): {"frame": mode/color, "chain": {...}, "position": {...}}
        """

        # --- Step 0: Handle batched coordinates (shape: batch x N x 3) ---
        batch_size = None
        coords_batch = None
        if isinstance(coords, np.ndarray) and coords.ndim == 3:
            batch_size = coords.shape[0]
            coords_batch = coords
        elif isinstance(coords, (list, tuple)) and len(coords) > 0:
            try:
                arr = np.asarray(coords)
                if arr.ndim == 3:
                    batch_size = arr.shape[0]
                    coords_batch = arr
            except Exception:
                pass  # Fall back to single-frame handling

        if batch_size is not None and batch_size > 0:
            def _slice(feature, idx):
                if feature is None:
                    return None
                if isinstance(feature, np.ndarray):
                    if feature.ndim >= 1 and feature.shape[0] == batch_size:
                        return feature[idx]
                    return feature
                if isinstance(feature, (list, tuple)):
                    if len(feature) == batch_size:
                        return feature[idx]
                    return feature
                return feature

            # Suppress per-frame live sends and emit one incremental update at the end
            live_before = self._is_live
            if live_before:
                self._is_live = False

            for i in range(batch_size):
                self.add(
                    coords_batch[i],
                    _slice(plddts, i),
                    _slice(chains, i),
                    _slice(position_types, i),
                    pae=_slice(pae, i),
                    # ...and each named map on its own, so `maps={"contact":
                    # [m0, m1, ...]}` fans out the way `pae=[...]` does while
                    # `maps={"contact": m}` is shared by every frame.
                    maps=({k: _slice(v, i) for k, v in maps.items()}
                          if maps else None),
                    scatter=_slice(scatter, i),
                    name=name,
                    align=align,
                    position_names=_slice(position_names, i),
                    residue_numbers=_slice(residue_numbers, i),
                    atom_types=_slice(atom_types, i),
                    position_elements=_slice(position_elements, i),
                    contacts=contacts,  # contacts/bonds/color assumed shared across batch
                    bonds=bonds,
                    color=color,
                    scatter_config=scatter_config,
                    allow_reflection=allow_reflection,
                )

            # Restore live flag and send all new frames in one incremental message
            if live_before:
                self._is_live = True
                self._send_incremental_update()
            return
        
        # --- Step 1: Handle object creation BEFORE touching alignment state ---
        # Doing this first avoids wiping a rotation that was just set
        # when new_obj() resets internal alignment variables.
        # If a name is provided, treat it as an object name and check if we need a new object
        create_new_object = False
        if name is not None:
            target_obj = self._find_object_by_name(name)
            if target_obj is not None:
                # Object with this name already exists, add to it
                self._current_object_data = target_obj["frames"]
            elif self.objects and self.objects[-1]["name"] != name:
                # Different name and no matching object exists, create new object
                create_new_object = True
        elif not self.objects:
            # No name provided and no objects exist, create first object
            create_new_object = True

        if create_new_object or not self.objects:
            self.new_obj(name, scatter_config=scatter_config)
        
        is_first_frame = len(self._current_object_data) == 0 if self._current_object_data is not None else False

        # --- Step 1.5: Validate and normalize scatter data ---
        if scatter is not None:
            # Accept multiple formats: [x, y], (x, y), {"x": x, "y": y}
            if isinstance(scatter, dict) and "x" in scatter and "y" in scatter:
                scatter = [scatter["x"], scatter["y"]]
            elif isinstance(scatter, (list, tuple)) and len(scatter) == 2:
                scatter = list(scatter)  # Ensure it's a list
            else:
                raise ValueError(
                    "scatter must be [x, y], (x, y), or {'x': x, 'y': y} "
                    f"for a single point per frame, got: {type(scatter)}"
                )

            # Validate values are numeric
            try:
                x, y = float(scatter[0]), float(scatter[1])
            except (ValueError, TypeError) as e:
                raise ValueError(f"scatter values must be numeric: {e}")

            scatter = [x, y]  # Normalized format

        # --- Step 2: Update Python-side alignment state ---
        self._update(coords, plddts, chains, position_types, pae, scatter,
            align=align, position_names=position_names, residue_numbers=residue_numbers, atom_types=atom_types,
            allow_reflection=allow_reflection,
            position_elements=position_elements, sidechain_atoms=sidechain_atoms,
            maps=maps)
        data_dict = self._get_data_dict() # This reads the full, correct data

        data_dict["name"] = None  # Don't set frame-level name; use object name instead

        # --- Step 3: Store rotation matrix and center on first frame ---
        if is_first_frame:
            # NO rotation_matrix. Nothing in Python sets one now that best_view
            # is gone - the browser chooses the angle - so writing the key would
            # only ever write None. The renderer still HAS the field, because a
            # TM-align transform lives there, but that is set in the browser and
            # never travels in this direction.
            if self._center is not None:
                self.objects[-1]["center"] = self._center.tolist()
        else:
            # In overlay mode, update center to encompass all frames
            if self.config["overlay"]["enabled"]:
                # Get all frames' coordinates and calculate combined center
                all_coords = []
                for frame in self._current_object_data:
                    all_coords.append(np.array(frame["coords"]))
                # Add current frame
                all_coords.append(self._coords)

                # Calculate center from all frames combined
                combined_coords = np.vstack(all_coords)
                updated_center = combined_coords.mean(axis=0)

                # Update stored center
                self._center = updated_center
                self.objects[-1]["center"] = updated_center.tolist()

        # --- Step 4: Save data to Python list ---
        self._current_object_data.append(data_dict)

        # --- Step 6: Process contacts if provided ---
        if contacts is not None:
            processed_contacts = self._process_contacts(contacts)
            if processed_contacts:
                self.objects[-1]["contacts"] = processed_contacts

        # --- Step 7: Process bonds if provided ---
        if bonds is not None:
            processed_bonds = self._process_bonds(bonds)
            if processed_bonds:
                self.objects[-1]["bonds"] = processed_bonds

        # --- Step 8: Process color if provided ---
        if color is not None:
            # Check if color is already normalized (has "type" and "value" keys)
            if isinstance(color, dict) and "type" in color and "value" in color:
                # Already normalized (e.g., from load_state)
                data_dict["color"] = color
            else:
                # Needs normalization (e.g., from user input)
                normalized_color = _normalize_color(color)
                if normalized_color:
                    data_dict["color"] = normalized_color

        # --- Step 8.5: Process scatter_config if provided ---
        if scatter_config is not None and isinstance(scatter_config, dict):
            validated_config = {}

            # Optional: xlabel, ylabel
            if "xlabel" in scatter_config:
                validated_config["xlabel"] = str(scatter_config["xlabel"])
            if "ylabel" in scatter_config:
                validated_config["ylabel"] = str(scatter_config["ylabel"])

            # Optional: xlim, ylim (must be [min, max] tuples)
            if "xlim" in scatter_config:
                xlim = scatter_config["xlim"]
                if isinstance(xlim, (list, tuple)) and len(xlim) == 2:
                    validated_config["xlim"] = [float(xlim[0]), float(xlim[1])]

            if "ylim" in scatter_config:
                ylim = scatter_config["ylim"]
                if isinstance(ylim, (list, tuple)) and len(ylim) == 2:
                    validated_config["ylim"] = [float(ylim[0]), float(ylim[1])]

            # Store in object (merge with existing config if present, only on first frame)
            if is_first_frame:
                existing_config = self.objects[-1].get("scatter_config") or {}
                # Merge: validated_config takes precedence over existing
                merged_config = {**existing_config, **validated_config}
                self.objects[-1]["scatter_config"] = merged_config

        # --- Step 9: Send message if in "live" mode ---
        if self._is_live:
            payload = data_dict.copy()
            if "contacts" in self.objects[-1]:
                payload["contacts"] = self.objects[-1]["contacts"]
            if "bonds" in self.objects[-1]:
                payload["bonds"] = self.objects[-1]["bonds"]

            self._send_incremental_update()

    def replace(self, coords, plddts=None, chains=None, position_types=None, pae=None, scatter=None,
                name=None, align=True, position_names=None, residue_numbers=None, atom_types=None, contacts=None, bonds=None, color=None, scatter_config=None, allow_reflection=False, position_elements=None, sidechain_atoms=None, maps=None):
        """
        Replace frame(s) for an object (streaming mode).

        Behavior depends on persistence setting:
        - persistence=False: Replaces ALL frames → always 1 frame (no history)
        - persistence=True: Replaces LAST frame only → builds up trajectory over time
        
        Optimized for real-time visualization where you want to update incrementally.
        """
        # Ensure live viewer exists
        if not self._is_live:
            self.show()

        # Default object name
        if name is None:
            name = self.objects[-1]["name"] if self.objects else "0"

        # Create/ensure object
        target_obj = self._find_object_by_name(name)
        if target_obj is None:
            self.new_obj(name, scatter_config=scatter_config)
            target_obj = self.objects[-1]
        elif scatter_config is not None and isinstance(scatter_config, dict):
            existing_cfg = target_obj.get("scatter_config") or {}
            target_obj["scatter_config"] = {**existing_cfg, **scatter_config}

        # Update internal state and build frame
        self._update(coords, plddts=plddts, chains=chains, position_types=position_types, pae=pae,
                     scatter=scatter, align=align, position_names=position_names,
                     residue_numbers=residue_numbers, atom_types=atom_types,
                     allow_reflection=allow_reflection,
                     position_elements=position_elements,
                     sidechain_atoms=sidechain_atoms, maps=maps)

        frame_data = self._get_data_dict()
        if color is not None:
            if isinstance(color, dict) and "type" in color and "value" in color:
                frame_data["color"] = color
            else:
                normalized_color = _normalize_color(color)
                if normalized_color:
                    frame_data["color"] = normalized_color

        # Merge per-object metadata
        if contacts is not None:
            target_obj["contacts"] = self._process_contacts(contacts) or target_obj.get("contacts")
        if bonds is not None:
            target_obj["bonds"] = self._process_bonds(bonds) or target_obj.get("bonds")
        if color is not None and "color" in frame_data:
            target_obj["color"] = frame_data["color"]

        meta = {}
        if target_obj.get("contacts") is not None:
            meta["contacts"] = target_obj["contacts"]
        if target_obj.get("bonds") is not None:
            meta["bonds"] = target_obj["bonds"]
        if target_obj.get("scatter_config") is not None:
            meta["scatter_config"] = target_obj["scatter_config"]
        if target_obj.get("color") is not None:
            meta["color"] = target_obj["color"]

        # Emit replace update
        self._send_replace_update(name, frame_data, meta)

        # Update local frame storage based on persistence mode
        if self._persistence:
            # persistence=True: Replace only the last frame (build trajectory)
            if len(target_obj["frames"]) > 0:
                target_obj["frames"][-1] = frame_data
            else:
                target_obj["frames"] = [frame_data]
        else:
            # persistence=False: Replace all frames (streaming mode, no history)
            target_obj["frames"] = [frame_data]

    def _positions_on_object(self, verb, name, chain, position, target_obj=None):
        """(the object, the position indices) for a per-object setter.

        ONE READING OF position= AND chain=, for the verbs that write a map
        keyed by position index onto an object - set_sse and set_opacity. It
        was written out inside set_sse, and a second copy in the next verb is
        a second place for the tuple rule to be half-remembered.
        """
        if target_obj is None:
            if not self.objects:
                print(f"Error: No objects loaded. Cannot {verb}.")
                return None, []
            target_obj = self.objects[-1] if name is None else next(
                (o for o in self.objects if o.get("name") == name), None)
            if target_obj is None:
                print(f'Error: Object "{name}" not found.')
                return None, []
        indices = []
        if position is not None:
            if isinstance(position, int):
                indices = [int(position)]
            elif isinstance(position, tuple) and len(position) == 2:
                indices = list(range(int(position[0]), int(position[1])))
            elif isinstance(position, (list, range)):
                indices = [int(p) for p in position]
            else:
                raise ValueError(
                    "position must be an int, list, range or (start, end) tuple.")
        if chain is not None:
            frames = target_obj.get("frames") or []
            chains = frames[0].get("chains") if frames else None
            if not chains:
                print("Error: object has no chain information.")
                return None, []
            indices += [i for i, c in enumerate(chains) if c == chain]
        if not indices:
            raise ValueError(f"{verb} needs position= and/or chain=.")
        return target_obj, indices

    @staticmethod
    def _selector(name=None, chain=None, position=None):
        """
        Python's three selector arguments as ONE selector dict, in the JS
        selector's own words, so nothing has to translate it on arrival.
        `positions` is the renderer's index into what it draws, which is what
        Python's `position` has always meant.

        Returns None when nothing was named - which every caller reads as "all
        of it" or "off", and neither needs a second spelling.
        """
        if name is None and chain is None and position is None:
            return None
        sel = {}
        if name is not None:
            sel["object"] = str(name)
        if chain is not None:
            sel["chain"] = str(chain)
        if position is not None:
            if isinstance(position, int):
                sel["positions"] = [int(position)]
            elif isinstance(position, tuple) and len(position) == 2:
                sel["positions"] = list(range(int(position[0]), int(position[1])))
            elif isinstance(position, (list, range)):
                sel["positions"] = [int(p) for p in position]
            else:
                raise ValueError(
                    "position must be an int, list, range or (start, end)"
                    " tuple.")
        return sel

    def clip(self, name=None, chain=None, position=None):
        """
        Cut a slab as deep as a selection, and keep it over that selection.

        The depth is the selection's own depth along the view - there is no
        thickness to set. To cut deeper, clip to less. The renderer refits it
        every frame, so it follows the residues as the structure turns rather
        than staying at a fixed depth.

        Args:
            name (str, optional): Object to clip to. Defaults to the last added.
            chain (str, optional): Clip to a whole chain.
            position (int, list, tuple, range, optional): Position index or
                indices. A 2-tuple is a half-open range, matching set_color.

        Examples:
            view.clip(position=(40, 60))   # a slab over residues 40-59
            view.clip(chain="B")           # ...as deep as chain B
            view.clip()                    # off

        Note:
            The same slab the website's Clip panel sets and the embed's
            `v.clip(sel)` asks for - one implementation, in parts/clip.js,
            which every build already carried and none but the website could
            reach.
        """
        self._clip = self._selector(name=name, chain=chain, position=position)
        if self._is_live:
            self._send_incremental_update()

    def show_sidechains(self, name=None, chain=None, position=None):
        """
        Draw these residues' side chains.

            view = py2Dmol.view(sidechains=True)   # REQUIRED - see below
            view.add_pdb("3PTB")
            view.show_sidechains(position=(40, 60))
            view.show_sidechains(chain="A")
            view.hide_sidechains()                 # all of them off again

        Relative, both of them: show adds to what is drawn and hide subtracts
        from it, and with nothing named the selector means every residue. So
        show_sidechains(chain="A") then hide_sidechains(position=45) is chain A
        without residue 45.

        IT NEEDS THE ATOMS, AND THEY ARE NOT SENT BY DEFAULT. A side chain is
        drawn from its own coordinates, which is a per-frame cost - so
        py2Dmol.view(sidechains=True) is what carries them, and without it
        there is nothing to draw and this raises. See view()'s `sidechains`.

        Args:
            name (str, optional): Object to draw in. Defaults to the current.
            chain (str, optional): A whole chain's side chains.
            position (int, list, tuple, range, optional): Position index or
                indices. A 2-tuple is a half-open range, matching set_color.

        Note:
            The same verb the embed's `v.showSidechains(sel)` calls and the
            website's selection panel drives - one implementation, in
            parts/sidechains.js. focus() draws a neighbourhood's side chains
            for you; this is how to name them yourself.
        """
        return self._request_sidechains(True, name, chain, position)

    def hide_sidechains(self, name=None, chain=None, position=None):
        """
        Take these residues' side chains away again.

            view.hide_sidechains(position=45)   # one of them
            view.hide_sidechains()              # all of them

        See show_sidechains() - this is its other half, and with nothing named
        it clears every side chain that is out.
        """
        return self._request_sidechains(False, name, chain, position)

    def _request_sidechains(self, on, name, chain, position):
        sel = self._selector(name=name, chain=chain, position=position)
        # HIDE-EVERYTHING IS A RESET, and it is what keeps this list bounded:
        # nothing before it can still be showing, so the requests before it
        # cannot matter to the replay.
        if not on and sel is None:
            self._sidechains = []
            self._sent_sidechains = 0
        self._sidechains.append({"sel": sel, "on": bool(on)})
        if self._is_live:
            self._send_incremental_update()
        return self

    def focus(self, name=None, chain=None, position=None, cutoff=None):
        """
        Look at one residue or ligand and what it is doing.

            view.focus(chain="C", position=0)   # the ligand and its pocket
            view.focus(position=(40, 41))       # one residue, close up
            view.focus()                        # back out again

        Four things at once, and the next call replaces them rather than
        piling up: the residue is selected, the side chains of everything
        within 5 A of it are drawn (and the last focus's are taken away), the
        camera moves in on the neighbourhood, and a slab is cut around it.

        IT DOES NOT TURN THE STRUCTURE. Only the centre and the zoom move, so
        focusing from one residue to the next walks THROUGH a structure rather
        than spinning it - which is the difference between this and orient().

        Args:
            name (str, optional): Object to focus in. Defaults to the current.
            chain (str, optional): Focus on a whole chain.
            position (int, list, tuple, range, optional): Position index or
                indices. A 2-tuple is a half-open range, matching set_color.
            cutoff (float, optional): How near counts as the neighbourhood, in
                Angstrom. Default 5 - a hydrogen bond is under 3.5 and a salt
                bridge under 4, and past about 6 it is the whole
                neighbourhood.

        Note:
            With nothing named this CLEARS the focus, putting back the side
            chains, the slab and the camera it found. That is why it is one
            verb rather than a focus() and an unfocus().
        """
        sel = self._selector(name=name, chain=chain, position=position)
        if sel is not None and cutoff is not None:
            sel = dict(sel)
            sel["cutoff"] = float(cutoff)
        self._focus = sel
        if self._is_live:
            self._send_incremental_update()

    def set_slots(self, *views, count=None, big=None, small=None):
        """
        Choose what each slot shows.

            view = py2Dmol.view(pae=True)
            view.add_pdb("AF-Q5VSL9")
            view.set_slots("pae")                       # PAE first
            view.set_slots("structure", "contact")      # slot 1, slot 2
            view.set_slots(None, "contact")             # slot 1 automatic
            view.set_slots("pae", count=1)              # ONE box, tabs over it
            view.set_slots()                            # back to automatic

        A viewer is an ordered list of slots - slot 1 where the structure is,
        slot 2 where the heatmap is - and each can show the structure, any map
        the frames carry (by its key: "pae", "contact", ...) or the scatter
        plot. The same tabs are over every slot, so a reader can swap them by
        hand; this is the same choice made from code.

        Args:
            *views (str): one name per slot, in order: "structure", "scatter",
                or a map's key. `None` in the list hands that slot back to the
                automatic layout, which is not the same as leaving it out -
                a slot you do not name keeps whatever it was told last.

                A SHORT LIST NAMES THE SLOTS IT REACHES and says nothing about
                the rest, so `set_slots("pae")` puts the PAE first and leaves
                the second box exactly as it was. How many boxes there are is
                a different question with its own answer, below.
            count (int, optional): how many slots to use. 1 is one box with
                every view on its tab strip, which is what a notebook cell
                that already chose its own width usually wants; it is also
                `py2Dmol.view(slots=1)`. None leaves the number alone.
            big, small (str, optional): the names this took before the slots
                were numbered, still accepted and still meaning slots 1 and 2.
                `small="none"` (or False) is `count=1`.

        Note:
            A STANDING CHOICE, not a move. A map named before it exists - a PAE
            for a prediction still running - takes its slot when it arrives,
            and until then the slot shows what it would have anyway. With
            nothing named the layout is automatic: the structure first, a map
            beside it, and a map first when there is no structure to draw.
        """
        for v in views:
            if v is not None and not isinstance(v, str):
                raise ValueError(
                    'a slot takes a view name - "structure", "scatter" or a'
                    f" map's key - or None to leave it as it is, not {v!r}")
        if small is not None and small is not False and not isinstance(small, str):
            raise ValueError(
                'small must be a view name, "none" for no second slot, or'
                f' None to leave it as it is - not {small!r}')
        if count is not None and (not isinstance(count, int)
                                  or isinstance(count, bool) or count < 1):
            raise ValueError(f"count is how many slots to use, 1 or more"
                             f" - not {count!r}")
        # NAMING ONE SLOT LEAVES THE OTHERS ALONE. With one box the default,
        # `set_slots("pae")` must not quietly bring the second one back - the
        # caller said which view they wanted first, not how many boxes they
        # wanted. `set_slots()` with nothing is how you ask for automatic.
        if not views and count is None and big is None and small is None:
            self._slots = None
            if self._is_live:
                self._send_incremental_update()
            return
        # 🔴 A SLOT NAMED None IS AUTOMATIC; A SLOT NOT NAMED IS UNCHANGED,
        # and those are different answers - `set_slots(None, "contact")` hands
        # the first box back to the layout, where `set_slots("contact")` does
        # not touch the second. So what is merged is the positions the caller
        # WROTE, not the values they wrote there.
        named = {i: v for i, v in enumerate(views)}
        for i, v in ((0, big), (1, small)):
            if v is None:
                continue
            if v is False or v == "none":
                count = i if count is None else count
            else:
                named[i] = v
        current = _normalize_slots(self._slots) or {"views": [], "count": None}
        got = list(current["views"])
        while named and len(got) <= max(named):
            got.append(None)
        for i, v in named.items():
            got[i] = v
        # NO TRAILING TRIM. An explicit null is "this slot is automatic" and
        # has to travel: the browser's own `want` persists between calls (a
        # reader's tab click writes it too), so a list that stops short of a
        # slot leaves whatever was last asked for standing there.
        current["views"] = got
        if count is not None:
            current["count"] = count
        self._slots = current
        if self._is_live:
            self._send_incremental_update()

    def show_objects(self, names=None):
        """
        Draw several objects at once, or go back to one at a time.

            view.show_objects()                # every object loaded
            view.show_objects(["apo", "holo"]) # those two
            view.show_objects("apo")           # just that one
            view.show_objects([])              # nothing

        `overlay=True` shows every FRAME of one object; this shows every
        OBJECT. The camera widens once to take in whatever is newly on screen.

        The renderer has drawn several objects at once since the website grew
        its Multi button, and the embed has exposed it as `v.showObjects()`;
        Python had no way to ask for it. `py2Dmol.view(multi=True)` is the same
        thing as a flag, resolved at show() time.

        Args:
            names (str, list, optional): Object names to draw. None (the
                default) means every object that has been added.

        Note:
            "All of them" is resolved here, at the moment of the call, so what
            travels to the browser is always an explicit list.

            NAMING A SET TURNS `multi=True` OFF. The flag means "every object,
            including the ones not added yet", which is a standing instruction
            rather than a list; a caller who names a set has replaced it, and
            leaving the flag on would put the next add() back on screen behind
            their back.
        """
        if names is None:
            self._shown_objects = [o["name"] for o in self.objects]
        else:
            self.config.pop("multi", None)
            if isinstance(names, str):
                self._shown_objects = [names]
            else:
                self._shown_objects = [str(n) for n in names]
        if self._is_live:
            self._send_incremental_update()

    def orient(self, name=None, chain=None, position=None, animate=True):
        """
        Turn the structure to face the reader.

            view.orient()                   # best view of what is on screen
            view.orient(chain="B")          # ...of chain B
            view.orient(position=(40, 60))  # ...of a loop, close up

        A viewer already does this once, unprompted, when the first frame
        lands. This is for afterwards - after show_objects(), after a colour or
        a clip has made some other part of the structure the point.

        Args:
            name (str, optional): Object to frame. Defaults to the current one.
            chain (str, optional): Frame a whole chain.
            position (int, list, tuple, range, optional): Position index or
                indices. A 2-tuple is a half-open range, matching set_color.
            animate (bool): Fly there (default) or jump. A static viewer always
                jumps - it has only just appeared, and a cell that opens
                mid-flight reads as a bug rather than a flourish.

        Note:
            The search is parts/orient.js's, the one the website's Orient
            button, the notebook's Orient button and the first frame all use.
            It orients on WHAT YOU CAN SEE: a hidden residue cannot pull the
            view towards itself.
        """
        # ONE OBJECT, SELECTOR AND OPTIONS TOGETHER, because that is the shape
        # parts/orient.js's orientTo already takes - the same call the embed's
        # v.orient() makes. Nothing on either side has to unpack it.
        #
        # AN ACTION, NOT A STATE. Queued rather than stored: the same request
        # asked for twice means fly there twice, and a state that is diffed
        # against what was last sent would drop the second.
        req = dict(self._selector(name=name, chain=chain, position=position) or {})
        req["animate"] = bool(animate)
        self._orient_request = req
        if self._is_live:
            self._send_incremental_update()

    @staticmethod
    def _coerce_finite_float(value):
        if hasattr(value, "tolist") and callable(value.tolist) and getattr(value, "ndim", None) == 0:
            value = value.tolist()
        if isinstance(value, bool) or not isinstance(value, numbers.Real):
            return None
        try:
            num = float(operator.index(value)) if isinstance(value, numbers.Integral) else float(value)
        except (OverflowError, TypeError, ValueError):
            return None
        return num if math.isfinite(num) else None

    @classmethod
    def _is_finite_number(cls, value):
        return cls._coerce_finite_float(value) is not None

    @staticmethod
    def _coerce_sequence(value):
        if hasattr(value, "tolist") and callable(value.tolist):
            value = value.tolist()
        return value if isinstance(value, (list, tuple)) else None

    @classmethod
    def _validate_vector_field(cls, value, keys, field_name, positive_only=False):
        if value is None:
            return None
        suffix = " > 0" if positive_only else ""
        seq = cls._coerce_sequence(value)
        if seq is not None:
            if len(seq) != len(keys):
                raise ValueError(
                    f"set_view: {field_name} sequence must contain {len(keys)} finite numbers{suffix}"
                )
            nums = [cls._coerce_finite_float(v) for v in seq]
            if any(v is None or (positive_only and v <= 0) for v in nums):
                raise ValueError(
                    f"set_view: {field_name} sequence must contain {len(keys)} finite numbers{suffix}"
                )
            return dict(zip(keys, nums))
        if isinstance(value, dict):
            if set(value.keys()) != set(keys):
                raise ValueError(
                    f"set_view: {field_name} dict must have finite numeric {', '.join(keys)}{suffix}"
                )
            nums = [cls._coerce_finite_float(value[k]) for k in keys]
            if any(v is None or (positive_only and v <= 0) for v in nums):
                raise ValueError(
                    f"set_view: {field_name} dict must have finite numeric {', '.join(keys)}{suffix}"
                )
            return dict(zip(keys, nums))
        shape_hint = ", ".join(keys)
        raise TypeError(f"set_view: {field_name} must be None, [{shape_hint}], or {{{shape_hint}}}")

    @classmethod
    def _validate_view_payload(cls, raw):
        if not isinstance(raw, dict):
            raise TypeError(f"set_view: view must be a dict, got {type(raw).__name__}")
        if not raw:
            raise ValueError("set_view: at least one camera field is required")

        allowed_keys = {
            "rotation", "rotation_matrix", "zoom", "ortho", "perspective",
            "focalLength", "focal_length", "center", "extent",
            "extentAspect", "extent_aspect",
        }
        unknown = [k for k in raw if k not in allowed_keys]
        if unknown:
            raise ValueError(f"set_view: unknown camera field(s): {unknown}")
        if "rotation" in raw and "rotation_matrix" in raw:
            raise ValueError("set_view: pass 'rotation' or 'rotation_matrix', not both")
        if "ortho" in raw and "perspective" in raw:
            raise ValueError("set_view: pass 'ortho' or 'perspective', not both")
        if "focalLength" in raw and "focal_length" in raw:
            raise ValueError("set_view: pass 'focalLength' or 'focal_length', not both")
        if "extentAspect" in raw and "extent_aspect" in raw:
            raise ValueError("set_view: pass 'extentAspect' or 'extent_aspect', not both")

        out = {}

        if "rotation" in raw or "rotation_matrix" in raw:
            rot = cls._coerce_sequence(raw.get("rotation", raw.get("rotation_matrix")))
            if rot is None or len(rot) != 3:
                raise ValueError("set_view: rotation must be a 3x3 numeric matrix")
            mat = []
            for row in rot:
                row_seq = cls._coerce_sequence(row)
                if row_seq is None or len(row_seq) != 3:
                    raise ValueError("set_view: rotation must be a 3x3 numeric matrix")
                nums = []
                for v in row_seq:
                    num = cls._coerce_finite_float(v)
                    if num is None:
                        raise ValueError("set_view: rotation entries must be finite numbers")
                    nums.append(num)
                mat.append(nums)
            out["rotation"] = mat

        if "zoom" in raw:
            z = cls._coerce_finite_float(raw["zoom"])
            if z is None or z <= 0:
                raise ValueError("set_view: zoom must be a finite number > 0")
            out["zoom"] = z

        if "ortho" in raw:
            o = cls._coerce_finite_float(raw["ortho"])
            if o is None or o < 0.0 or o > 1.0:
                raise ValueError("set_view: ortho must be a finite number between 0 and 1")
            out["ortho"] = o
        elif "perspective" in raw:
            p = raw["perspective"]
            if not isinstance(p, bool):
                raise TypeError("set_view: perspective must be a bool")
            out["ortho"] = 0.5 if p else 1.0

        if "focalLength" in raw or "focal_length" in raw:
            fl = cls._coerce_finite_float(raw.get("focalLength", raw.get("focal_length")))
            if fl is None or fl <= 0:
                raise ValueError("set_view: focalLength must be a finite number > 0")
            out["focalLength"] = fl

        if "center" in raw:
            out["center"] = cls._validate_vector_field(raw["center"], ("x", "y", "z"), "center")

        if "extent" in raw:
            ext = raw["extent"]
            if ext is None:
                out["extent"] = None
            else:
                ext_f = cls._coerce_finite_float(ext)
                if ext_f is None or ext_f <= 0:
                    raise ValueError("set_view: extent must be None or a finite number > 0")
                out["extent"] = ext_f

        if "extentAspect" in raw or "extent_aspect" in raw:
            asp = raw.get("extentAspect", raw.get("extent_aspect"))
            out["extentAspect"] = cls._validate_vector_field(
                asp, ("x", "y"), "extentAspect", positive_only=True
            )

        json.dumps(out, allow_nan=False)
        return out

    def set_view(self, view=None, **kwargs):
        """
        Set the camera view (rotation, zoom, ortho/perspective, center, extent).

        Accepts a camera dict matching ``getView()`` (or keyword arguments) and
        queues/sends it via the viewer command transport.

        Args:
            view (dict, optional): Camera view dict with keys from ``rotation``,
                ``zoom``, ``ortho``, ``perspective``, ``focalLength``, ``center``,
                ``extent``, ``extentAspect``.
            **kwargs: Individual camera fields (merged over ``view`` if both given).

        Returns:
            view: self, so calls chain.
        """
        if view is not None:
            if not isinstance(view, dict):
                raise TypeError(f"set_view: view must be a dict or None, got {type(view).__name__}")
            merged = dict(view)
            merged.update(kwargs)
        else:
            merged = dict(kwargs)

        self._view_request = self._validate_view_payload(merged)
        if self._is_live:
            self._send_incremental_update()
        return self

    def set_frame_policy(self, policy, name=None):
        """
        What this object does when the timeline runs past its last frame.

        Several objects on screen share ONE timeline, as long as the longest
        of them - a frame index is a position in that timeline, not a clock
        each object keeps for itself. This says what a SHORTER object makes of
        a position it does not have a frame for.

        Args:
            policy (str): one of

                "hold" (the default) - stop on the last frame. "There is no
                    more data." A static reference structure beside a
                    trajectory is one frame held, which is what you want.
                "loop" - start again from frame 0. Says the object is
                    PERIODIC, which an MD run or a folding path is not; right
                    for two independent simulations played side by side.
                "stretch" - spread this object's whole trajectory over the
                    whole timeline, so a 20-frame run plays in step with a
                    100-frame one. Says the two are the SAME process sampled
                    at different rates, and invents a correspondence between
                    frames if they are not.

            name (str, optional): Object to apply to. Defaults to the last one
                added.

        Examples:
            view.add(ref)                          # 1 frame
            view.add(traj, name="run")             # 100 frames
            view.set_frame_policy("loop", "run")

        Note:
            With equal frame counts all three policies are the identity, so
            this only ever matters for objects of differing length. "hold" is
            the default because it is the only one that does not assert
            something about data that is not there.
        """
        allowed = ("hold", "loop", "stretch")
        p = str(policy).lower() if policy is not None else "hold"
        if p not in allowed:
            raise ValueError(
                f'Invalid frame policy "{policy}" - expected one of '
                + ", ".join(allowed) + ".")

        if not self.objects:
            print("Error: No objects loaded. Cannot set frame policy.")
            return
        target_obj = self.objects[-1] if name is None else next(
            (o for o in self.objects if o.get("name") == name), None)
        if target_obj is None:
            print(f'Error: Object "{name}" not found.')
            return

        target_obj["frame_policy"] = p
        # Same live-update path set_sse uses, so a change lands immediately in
        # an already-displayed viewer and is picked up by show() otherwise.
        if self._is_live:
            self._send_incremental_update()

    def set_sse(self, sse, name=None, chain=None, position=None):
        """
        Override the secondary structure of specific residues.

        The automatic assignment is good but not infallible, and a figure
        sometimes wants a region drawn as a helix or strand regardless. This is
        the same override the web interface's SSE control writes, so a structure
        looks the same however it was set up.

        Args:
            sse (str or None): "H" helix, "E" strand/sheet, "C" coil/loop, or
                None to clear the override and return those residues to the
                automatic assignment.
            name (str, optional): Object to apply to. Defaults to the last one added.
            chain (str, optional): Apply to every residue of this chain.
            position (int, list, tuple, range, optional): Position index/indices.
                A 2-tuple is a half-open range, matching set_color.

        Examples:
            view.set_sse("H", position=(20, 35))     # force 20-34 to helix
            view.set_sse("E", chain="B")             # all of chain B as strand
            view.set_sse(None, position=(20, 35))    # back to automatic

        Note:
            Overrides are stored by POSITION INDEX, so they belong to one
            object's numbering - the same limitation the GUI has.
        """
        if sse is not None:
            sse = str(sse).upper()
            if sse not in ("H", "E", "C"):
                raise ValueError(
                    f'Invalid sse "{sse}" - expected "H", "E", "C" or None.')

        if not self.objects:
            print("Error: No objects loaded. Cannot set secondary structure.")
            return
        target_obj = self.objects[-1] if name is None else next(
            (o for o in self.objects if o.get("name") == name), None)
        if target_obj is None:
            print(f'Error: Object "{name}" not found.')
            return

        target_obj, indices = self._positions_on_object(
            "set_sse", name, chain, position, target_obj)
        if target_obj is None:
            return

        # Stored on the object so it travels with it, exactly like `color`.
        current = dict(target_obj.get("sse") or {})
        for i in indices:
            if sse is None:
                current.pop(i, None)
                current.pop(str(i), None)
            else:
                current[i] = sse
        target_obj["sse"] = current or None
        # Same live-update path set_color uses, so a change lands immediately in
        # an already-displayed viewer and is simply picked up by show() otherwise.
        if self._is_live:
            self._send_incremental_update()

    def set_basepairs(self, pairs, name=None):
        """
        Override the base pairing of nucleic acid residues (DNA/RNA).

        Controls which nucleotides pair as rungs in the double helix cartoon.
        By default, base pairing is inferred from 3D coordinates, complementarity,
        and stacking. This method allows specifying canonical, non-canonical, or
        experimentally determined base pairs directly.

        Args:
            pairs (dict, list of tuples, or None):
                - dict mapping {pos1: pos2, ...}
                - list of tuples [(pos1, pos2), ...]
                - None to clear custom base pairs and return to automatic detection.
            name (str, optional): Object to apply to. Defaults to the last one added.

        Examples:
            view.set_basepairs([(0, 23), (1, 22), (2, 21)])  # duplex rungs
            view.set_basepairs({0: 23, 1: 22})
            view.set_basepairs(None)                         # return to automatic
        """
        if not self.objects:
            print("Error: No objects loaded. Cannot set base pairing.")
            return
        target_obj = self.objects[-1] if name is None else next(
            (o for o in self.objects if o.get("name") == name), None)
        if target_obj is None:
            print(f'Error: Object "{name}" not found.')
            return

        if pairs is None:
            target_obj["pairs"] = None
        elif isinstance(pairs, dict):
            current = {}
            for k, v in pairs.items():
                ik, iv = int(k), int(v)
                current[ik] = iv
                current[iv] = ik
            target_obj["pairs"] = current or None
        elif isinstance(pairs, (list, tuple)):
            current = {}
            for item in pairs:
                if isinstance(item, (list, tuple)) and len(item) == 2:
                    ik, iv = int(item[0]), int(item[1])
                    current[ik] = iv
                    current[iv] = ik
                else:
                    raise ValueError(f"Expected (pos1, pos2) pair, got {item}")
            target_obj["pairs"] = current or None
        else:
            raise TypeError("pairs must be a dict, list of tuples, or None")

        if self._is_live:
            self._send_incremental_update()

    def set_opacity(self, opacity, name=None, chain=None, position=None):
        """
        Fade residues so what is behind them shows through.

        The case this exists for is a side chain INSIDE the fold: drawn, in the
        scene, and hidden by the cartoon in front of it from every angle worth
        looking from - so moving the camera is not a fix. Fade the backbone
        over it instead.

        Args:
            opacity (float): 1 is solid, 0 hides it, anything between ghosts it.
            name (str, optional): Object name. Defaults to the last added.
            chain (str, optional): Chain id.
            position (int, list, tuple, range, optional): Position index/indices.
                A 2-tuple is a half-open range, matching set_color.

        Examples:
            view.set_opacity(0.25, position=(40, 90))   # ghost 40-89
            view.set_opacity(0.3, chain="A")            # ghost a whole chain
            view.set_opacity(1, chain="A")              # ...and back to solid

        Note:
            Stored by POSITION INDEX against the object, like set_sse and
            set_color, so it travels with the object and survives a save.

            🔴 IT IS A GPU EFFECT. The fade is drawn by dropping pixels on an
            ordered dither, which the WebGL painter does and the 2D fallback
            does not - a viewer that has fallen back to the canvas painter
            draws the structure solid. The panel hides its own slider there for
            the same reason.
        """
        try:
            alpha = float(opacity)
        except (TypeError, ValueError):
            raise ValueError(f"opacity must be a number in 0..1 - got {opacity!r}")
        if not (0.0 <= alpha <= 1.0):
            raise ValueError(f"opacity must be in 0..1 - got {alpha}")
        target_obj, indices = self._positions_on_object(
            "set_opacity", name, chain, position)
        if target_obj is None:
            return
        current = dict(target_obj.get("opacity") or {})
        for i in indices:
            if alpha >= 1.0:
                current.pop(i, None)
                current.pop(str(i), None)
            else:
                current[i] = alpha
        target_obj["opacity"] = current or None
        if self._is_live:
            self._send_incremental_update()

    def set_color(self, color, name=None, chain=None, position=None, frame=None):
        """
        Set or override color for an object, chain, position, or frame.

        Args:
            color: Color specification. Can be:
                   - String (mode): "chain", "plddt", "rainbow", "auto", "entropy", "deepmind"
                   - String (literal): "red", "#ff0000", etc.
                   - Dict: {"A": "red", "B": "blue"} when chain=True or position=True
                   - Dict (advanced): {"object": mode, "frames": {...}} (legacy format)
                   - None: CLEAR, as far as the same selector reaches - the
                     whole object, or just the chain / positions / frame named.
                     This is how set_color undoes itself, and it works on a
                     live viewer as well as before show().
            name (str, optional): Name of the object to color.
                                 If None, colors the last (most recently added) object.
            chain (str or bool, optional):
                   - str: Single chain ID to color (e.g., "A")
                   - True: Color is a dict mapping chains to colors
                   - None: No chain-specific coloring
            position (int, list, tuple, range, or bool, optional):
                   - int: Single position index to color
                   - list: List of position indices [5, 10, 15, 20]
                   - tuple: Range of positions (start, end) - e.g., (5, 15) colors 5-14
                   - range: Range object - e.g., range(5, 15) colors 5-14
                   - True: Color is a dict mapping positions to colors
                   - None: No position-specific coloring
            frame (int, optional): Specific frame index to color (0-based)

        Examples:
            # Simple: Color entire object
            viewer.set_color("red")
            viewer.set_color("plddt")

            # ...and off again
            viewer.set_color(None)                  # the whole object
            viewer.set_color(None, chain="A")       # chain A only, B untouched
            viewer.set_color(None, position=[2])    # one residue back to default

            # Chain-specific (SIMPLE!)
            viewer.set_color("red", chain="B")                    # Color chain B red
            viewer.set_color({"A": "red", "B": "blue"}, chain=True)  # Multiple chains

            # Position-specific (SIMPLE!)
            viewer.set_color("yellow", position=5)                # Color position 5 yellow
            viewer.set_color("red", position=[5, 10, 15])         # Color multiple positions
            viewer.set_color("blue", position=(10, 20))           # Color range 10-19
            viewer.set_color("green", position=range(0, 10))      # Color range 0-9
            viewer.set_color({0: "red", 10: "blue"}, position=True)  # Dict mapping

            # Frame-specific
            viewer.set_color("green", frame=0)                    # Color frame 0 green

            # Combined with a frame or an object
            viewer.set_color("red", chain="A", frame=0)           # Chain A, in frame 0 only
            viewer.set_color("green", position=(5, 15), frame=1)  # Positions 5-14 in frame 1
            viewer.set_color("yellow", position=[0, 5, 10], name="protein1")

            # chain= and position= TOGETHER are refused - they used to mean
            # the union and a selector elsewhere reads the pair as the
            # intersection. Write the two calls; they merge.

            # Legacy format still works
            viewer.set_color({"frames": {0: "red"}})
        """
        # Any branch below may rewrite a frame's colour (frame=, a {frame: ...}
        # spec, a removal), so the live path's frame-colour scan starts over.
        self._frame_colors_cache.clear()
        # Find the object
        if name is None:
            # Use last object
            if not self.objects:
                print("Error: No objects exist to color.")
                return
            target_obj = self.objects[-1]
            name = target_obj.get("name", "")
        else:
            target_obj = self._find_object_by_name(name)
            if target_obj is None:
                print(f"Error: Object '{name}' not found.")
                return

        # CHAIN AND POSITION TOGETHER MEANT UNION, AND EVERY OTHER SURFACE
        # NOW READS IT AS INTERSECTION.
        #
        # These are written as two independent maps and the renderer resolves
        # them by hierarchy, so set_color("red", chain="A", position=10) has
        # always coloured the WHOLE of chain A red and position 10 red - a
        # union. The docstring called that "chain B AND position 10", which
        # reads as the opposite, and py2Dmol.show's selector really does mean
        # the opposite: {chain: 'A', residues: [10]} is one residue.
        #
        # Rather than change what this does under callers who may be relying
        # on it, or leave one word meaning two things across two languages,
        # the combination is refused and the two-call spelling named. Either
        # key alone is unchanged.
        if chain is not None and position is not None:
            raise ValueError(
                "set_color(chain=..., position=...) is ambiguous and no longer"
                " accepted: it used to colour ALL of the chain and ALSO those"
                " positions, while a selector elsewhere in py2Dmol reads the"
                " same pair as an intersection. Say which you meant:\n"
                "    set_color(color, chain=...)   # then\n"
                "    set_color(color, position=...)\n"
                " for the union - the two writes merge - or pass only"
                " position=... for the residues themselves.")

        # Handle intuitive chain/position/frame parameters
        if chain is not None or position is not None:
            # Build advanced color dict from simple parameters
            advanced_color = {}

            # Handle chain coloring
            if chain is not None:
                if chain is True:
                    # Color is a dict: {"A": "red", "B": "blue"}
                    if isinstance(color, dict):
                        advanced_color["chain"] = color
                    else:
                        print("Error: When chain=True, color must be a dict like {'A': 'red', 'B': 'blue'}")
                        return
                else:
                    # chain is a string like "A"
                    advanced_color["chain"] = {str(chain): color}

            # Handle position coloring
            if position is not None:
                if position is True:
                    # Color is a dict: {0: "red", 5: "blue"}
                    if isinstance(color, dict):
                        advanced_color["position"] = color
                    else:
                        print("Error: When position=True, color must be a dict like {0: 'red', 5: 'blue'}")
                        return
                elif isinstance(position, int):
                    # Single position: position=5
                    advanced_color["position"] = {int(position): color}
                elif isinstance(position, (list, tuple, range)):
                    # Multiple positions or range
                    position_dict = {}

                    # Handle tuple as range (start, end)
                    if isinstance(position, tuple) and len(position) == 2:
                        position = range(position[0], position[1])

                    # Convert to list if range
                    if isinstance(position, range):
                        position = list(position)

                    # Build position dict
                    for pos in position:
                        position_dict[int(pos)] = color

                    advanced_color["position"] = position_dict
                else:
                    print(f"Error: position must be int, list, tuple, range, or True, got {type(position)}")
                    return

            # If frame is specified, apply to that frame only
            if frame is not None:
                frames = target_obj.get("frames", [])
                if isinstance(frame, int) and frame < len(frames):
                    if color is None:
                        _strip_advanced_color(frames[frame], advanced_color)
                        if self._is_live:
                            self._send_incremental_update()
                        return
                    # Get or create frame color dict
                    frame_color = frames[frame].get("color", {})
                    if isinstance(frame_color, dict) and frame_color.get("type") == "advanced":
                        # Merge with existing advanced color
                        existing = frame_color.get("value", {})
                        existing.update(advanced_color)
                        advanced_color = existing

                    # Normalize and store
                    normalized_color = _normalize_color(advanced_color)
                    if normalized_color:
                        frames[frame]["color"] = normalized_color
                else:
                    print(f"Error: Frame {frame} does not exist (object has {len(frames)} frames)")
                    return
            else:
                if color is None:
                    _strip_advanced_color(target_obj, advanced_color)
                    if self._is_live:
                        self._send_incremental_update()
                    return
                # Apply to object level - MERGE with existing advanced color
                normalized_color = _normalize_color(advanced_color)
                if normalized_color:
                    # Check if there's already an advanced color and merge
                    existing_color = target_obj.get("color")
                    if existing_color and existing_color.get("type") == "advanced":
                        # Merge the advanced dicts
                        existing_value = existing_color.get("value", {})
                        new_value = normalized_color.get("value", {})

                        # Merge chain dicts
                        if "chain" in new_value:
                            if "chain" not in existing_value:
                                existing_value["chain"] = {}
                            existing_value["chain"].update(new_value["chain"])

                        # Merge position dicts
                        if "position" in new_value:
                            if "position" not in existing_value:
                                existing_value["position"] = {}
                            existing_value["position"].update(new_value["position"])

                        # Update other keys
                        for key in ["object", "frame"]:
                            if key in new_value:
                                existing_value[key] = new_value[key]

                        target_obj["color"] = {"type": "advanced", "value": existing_value}
                    else:
                        target_obj["color"] = normalized_color
        else:
            # NO SELECTOR AND NO COLOUR IS "TAKE IT ALL OFF". _normalize_color
            # returns None for None, and this returned on that - so a colour
            # could be set and never unset, which also left set_color unable to
            # undo itself.
            if color is None:
                if frame is not None:
                    frames = target_obj.get("frames", [])
                    if isinstance(frame, int) and frame < len(frames):
                        frames[frame].pop("color", None)
                    else:
                        print(f"Error: Frame {frame} does not exist"
                              f" (object has {len(frames)} frames)")
                        return
                else:
                    target_obj["color"] = None
                if self._is_live:
                    self._send_incremental_update()
                return
            # Standard color normalization (backward compatible)
            normalized_color = _normalize_color(color)
            if normalized_color is None:
                return

            # Handle frame-level colors if specified in legacy format
            if normalized_color.get("type") == "advanced" and normalized_color.get("value", {}).get("frames"):
                frames_spec = normalized_color["value"]["frames"]
                frames = target_obj.get("frames", [])

                # Apply frame-level colors to each frame
                for frame_idx, frame_color_spec in frames_spec.items():
                    if isinstance(frame_idx, int) and frame_idx < len(frames):
                        # Normalize the frame color
                        frame_color = _normalize_color(frame_color_spec)
                        if frame_color:
                            frames[frame_idx]["color"] = frame_color

            # Handle specific frame parameter
            if frame is not None:
                frames = target_obj.get("frames", [])
                if isinstance(frame, int) and frame < len(frames):
                    frames[frame]["color"] = normalized_color
                else:
                    print(f"Error: Frame {frame} does not exist (object has {len(frames)} frames)")
                    return
            else:
                # Store at object level
                target_obj["color"] = normalized_color

        # Send update if in live mode.
        #
        # UNCONDITIONALLY. This used to read the resulting colour back and send
        # only if there was one, so taking a colour OFF a live viewer changed
        # Python and nothing else. _send_incremental_update decides for itself
        # whether there is anything to say, and now knows a removal is
        # something to say.
        if self._is_live:
            self._send_incremental_update()


    def add_pdb(self, filepath, chains=None, name=None, paes=None, align=True, use_biounit=True, biounit_name="1", load_ligands=True, filter_additives=True, contacts=None, scatter=None, color=None, scatter_config=None, maps=None):
        """
        Loads a structure from a local PDB or CIF file and adds it to the viewer
        as a new frame (or object).

        This method does *not* call .show().

        Multi-model files are added as a single object.

        Args:
            filepath (str): Path to the PDB or CIF file.
            chains (list, optional): Specific chains to load. Defaults to all.
            name (str, optional): Name for the object. If a different name is provided than the current object, a new object is created.
            paes (list, optional): List of PAE matrices to associate with each model.
            maps (dict, optional): more residue x residue matrices by name -
                see add(). A value that is a list as long as the model count
                is one matrix per model, the way `paes` is; anything else is
                shared by every model.
            align (bool, optional): If True, aligns subsequent frames to the first frame.
                                   Best-view rotation is ALWAYS computed for first frame. Defaults to True.
            use_biounit (bool): Build the biological assembly, which is what
                                the molecule actually is - a trimer rather than
                                one protomer. On by default, as on the website.
                                A file with no assembly records is loaded as it
                                is. False for the asymmetric unit.
            biounit_name (str): The name of the assembly to generate (default "1").
            load_ligands (bool): If True, loads ligand atoms. Defaults to True.
            filter_additives (bool): If True, leaves out buffers, cryoprotectants
                and counter-ions - what the crystal was grown in rather than what
                the molecule is. See CRYSTAL_ADDITIVES. Defaults to True.
            contacts: Optional contact restraints. Can be a filepath (str) or list of contact arrays.
            scatter: Optional scatter plot data for trajectory visualization. Can be:
                    - String: filepath to CSV file (first row = header with xlabel,ylabel; subsequent rows = x,y data)
                    - List/array: [[x1, y1], [x2, y2], ...] - one point per model/frame
                    When CSV is provided, xlabel/ylabel are extracted and scatter config is updated.
            color (str, optional): Color for this structure. Can be a color mode (e.g., "chain", "plddt",
                                  "rainbow", "auto", "entropy", "deepmind") or a literal color (e.g., "red", "#ff0000").
        """

        # Normalize paes: accept a single 2D matrix in addition to a list of matrices.
        # Distinguishes by checking the depth of nesting:
        #   paes=matrix        (ndarray/list-of-lists, ndim==2) → wrap as [matrix]
        #   paes=[m1, m2, ...] (list of 2D matrices, ndim==3)   → keep as-is
        if paes is not None:
            try:
                paes_arr = np.asarray(paes, dtype=float)
                if paes_arr.ndim == 2:
                    paes = [paes_arr]
                elif paes_arr.ndim == 3:
                    paes = [paes_arr[i] for i in range(paes_arr.shape[0])]
                # ndim 1 or other: leave as-is; _update will warn when it gets there
            except (ValueError, TypeError):
                # Jagged / mixed-size matrices (different chain counts per model).
                # Try element-wise conversion so each entry becomes a 2D numpy array.
                paes = [np.asarray(m, dtype=float) for m in paes]

        # Allow passing a 4-letter PDB code directly; fetch if local file is missing
        if isinstance(filepath, str) and len(filepath) == 4 and filepath.isalnum() and not os.path.exists(filepath):
            resolved = self._get_filepath_from_pdb_id(filepath)
            if resolved:
                filepath = resolved
        
        # --- Handle object naming logic FIRST ---
        # If name is provided, check if an object with that name already exists
        create_new_object = False
        if name is not None:
            target_obj = self._find_object_by_name(name)
            if target_obj is not None:
                # Add frames to existing object
                self._current_object_data = target_obj["frames"]
            elif self.objects and self.objects[-1]["name"] != name:
                # Different object name, create new
                create_new_object = True
        elif not self.objects:
            # No name provided and no objects exist, create first object
            create_new_object = True

        if create_new_object or not self.objects:
            self.new_obj(name, scatter_config=scatter_config)
        
        current_obj_name = self.objects[-1]["name"]
        
        # --- Process contacts if provided ---
        if contacts is not None:
            processed_contacts = self._process_contacts(contacts)
            if processed_contacts is not None:
                self.objects[-1]["contacts"] = processed_contacts

        # --- Process scatter if provided ---
        scatter_data = None
        scatter_xlabel = None
        scatter_ylabel = None
        if scatter is not None:
            processed_scatter = self._process_scatter(scatter)
            if processed_scatter is not None:
                if isinstance(processed_scatter, dict):
                    # CSV format - extract data and labels
                    scatter_data = processed_scatter["data"]
                    scatter_xlabel = processed_scatter["xlabel"]
                    scatter_ylabel = processed_scatter["ylabel"]

                    # Store labels in object-specific config instead of global config
                    if self.config["scatter"]["enabled"]:
                        if self.objects[-1]["scatter_config"] is None:
                            self.objects[-1]["scatter_config"] = {}
                        self.objects[-1]["scatter_config"]["xlabel"] = scatter_xlabel
                        self.objects[-1]["scatter_config"]["ylabel"] = scatter_ylabel
                else:
                    # List format - just data
                    scatter_data = processed_scatter

        # --- Load structure ---
        try:
            structure = gemmi.read_structure(filepath)
        except Exception as e:
            print(f"Error reading structure {filepath}: {e}")
            return
            
        models_to_process = []

        # --- BIO-UNIT LOGIC ---
        if use_biounit:
            if len(structure) == 0:
                print(f"Warning: Structure {filepath} has no models. Cannot generate biounit.")
                models_to_process = [] # Will be empty
            else:
                assembly_obj = next((a for a in structure.assemblies if a.name == biounit_name), None)

                if assembly_obj:
                    try:
                        how_to_name = gemmi.HowToNameCopiedChain.AddNumber
                        # EVERY MODEL, NOT THE FIRST. This built the assembly
                        # from structure[0] alone and kept only that, so asking
                        # for a biounit on an NMR ensemble threw away every
                        # model but one - which was survivable while this was
                        # off by default and is not now that it is on.
                        built = [gemmi.make_assembly(assembly_obj, model, how_to_name)
                                 for model in structure]
                        # ...AND ONLY IF IT ACTUALLY BUILDS SOMETHING. An
                        # assembly of one copy is the asymmetric unit, which is
                        # most structures - but make_assembly still renames the
                        # chains it copies, so A becomes A1 and every contact,
                        # colour or selection naming a chain stops resolving.
                        # Nothing gained, names lost. Compared by atom count,
                        # which is what expansion changes.
                        def _atoms(m):
                            return sum(len(res) for ch in m for res in ch)
                        if built and _atoms(built[0]) > _atoms(structure[0]):
                            models_to_process = built
                        else:
                            models_to_process = [model for model in structure]
                    except Exception as e:
                        print(f"Warning: Could not generate biounit '{biounit_name}' for {filepath}. Falling back to asymmetric unit. Error: {e}")
                        models_to_process = [model for model in structure]
                elif structure.assemblies:
                    # ...named one it does not have. Worth saying; a file with
                    # NO assemblies at all is not, since that is most files and
                    # this is now the default.
                    print(f"Warning: Biounit '{biounit_name}' not found in {filepath}."
                          f" Falling back to asymmetric unit.")
                    models_to_process = [model for model in structure]
                else:
                    models_to_process = [model for model in structure]

        # --- ASYMMETRIC UNIT, when asked for with use_biounit=False ---
        else:
            models_to_process = [model for model in structure]
        
        # --- Process all selected models (either the biounit or all ASU models) ---
        if not models_to_process and len(structure) > 0:
             print(f"Warning: No models selected or generated for {filepath}, but structure was loaded.")
             # This can happen if biounit fails but structure had no models
             
        for i, model in enumerate(models_to_process):
            (coords, plddts, position_chains, position_types, position_names,
             residue_numbers, position_elements,
             sidechain_atoms) = self._parse_model(model, chains, load_ligands=load_ligands,
                                                  filter_additives=filter_additives)

            if coords:
                coords_np = np.array(coords)
                plddts_np = np.array(plddts) if plddts else np.full(len(coords), 50.0)

                # Handle case where plddts might be empty from parse
                if len(coords_np) > 0 and len(plddts_np) != len(coords_np):
                    plddts_np = np.full(len(coords_np), 50.0)

                # Only add PAE matrix to the first model
                pae_to_add = paes[i] if paes and i < len(paes) else None

                # ...and the other heatmaps, per model the same way `paes`
                # is: `maps={"contact": [m0, m1]}` gives each model its own
                # and `maps={"contact": m}` gives them all the same one. A
                # value that is a dict is a map naming its own domain
                # (`{"data": m, "per_unit": 10}`) and is NOT a per-model list.
                maps_to_add = None
                if maps:
                    maps_to_add = {}
                    for key, m in maps.items():
                        if isinstance(m, (list, tuple)) and len(m) == len(models_to_process):
                            maps_to_add[key] = m[i]
                        else:
                            maps_to_add[key] = m

                # Extract scatter point for this model (if scatter data provided)
                scatter_to_add = scatter_data[i] if scatter_data and i < len(scatter_data) else None

                # Call add() - this will handle batch vs. live
                # Only pass name on first model to ensure all models go to same object
                model_name = name if i == 0 else None
                self.add(coords_np, plddts_np, position_chains, position_types,
                    pae=pae_to_add,
                    maps=maps_to_add,
                    scatter=scatter_to_add,
                    name=model_name,
                    align=align,
                    position_names=position_names,
                    residue_numbers=residue_numbers,
                    # ...and only where a ligand was loaded: an all-blank pair
                    # of arrays is a per-frame cost for nothing
                    # 🔴 GATED ON THE ELEMENTS THEMSELVES. This asked
                    # `any(position_atoms)` for both, so a file naming no
                    # atoms would have dropped its elements with them - the
                    # same gate src/io/parse.js had, and the names are gone.
                    position_elements=position_elements if any(position_elements) else None,
                    sidechain_atoms=sidechain_atoms or None,
                    color=color if i == 0 else None) # Only add color to first frame/model call


    @staticmethod
    def _crowded_ions(model):
        """Single-atom het residues this model has more than CROWD_ION_COUNT of.

        A ribosome's magnesiums, and nothing that is the subject of a picture:
        see CROWD_ION_COUNT.
        """
        counts = {}
        for chain in model:
            for residue in chain:
                if len(residue) != 1:
                    counts[residue.name] = -1        # not monoatomic, never crowd
                elif counts.get(residue.name, 0) >= 0:
                    counts[residue.name] = counts.get(residue.name, 0) + 1
        return {k for k, v in counts.items() if v > CROWD_ION_COUNT}

    def _parse_model(self, model, chains_filter, load_ligands=True, filter_additives=True):
        """
        Helper function to parse a gemmi.Model object.

        Returns:
            tuple: (coords, plddts, position_chains, position_types,
                    position_names, residue_numbers, position_elements)
            - residue_numbers: List of PDB residue sequence numbers (one per position)
            - position_elements: a ligand atom's element; blank at every
              position that stands for a whole residue rather than an atom
                              For ligands: multiple positions share the same residue number
        """
        coords = []
        plddts = []
        # THE IONS THIS MODEL HAS HUNDREDS OF, worked out once before the walk
        # below rather than per residue - see _crowded_ions.
        crowded = self._crowded_ions(model) if filter_additives else set()
        position_chains = []
        position_types = []
        position_names = []
        residue_numbers = []
        # ONE ENTRY PER POSITION, blank for everything that is not a ligand
        # atom: a backbone position stands for a whole residue, so "the atom"
        # there is a fact about the model rather than about the file.
        position_elements = []
        # [position, residue name, [[atom, x, y, z, element], ...]] per residue
        # that has a side chain. Empty unless view(sidechains=True).
        sidechain_atoms = []
        for chain in model:
            if chains_filter is None or chain.name in chains_filter:
                # Does this chain hold nucleic acid at all? Asked once per
                # chain, and it is what gates the structural ribose test below.
                chain_is_nucleic = any(
                    gemmi.find_tabulated_residue(r.name).is_nucleic_acid()
                    for r in chain
                    if gemmi.find_tabulated_residue(r.name) is not None)
                for residue in chain:
                    if residue.name == 'HOH':
                        continue

                    residue_info = gemmi.find_tabulated_residue(residue.name)
                    is_protein = residue_info.is_amino_acid()
                    is_nucleic = residue_info.is_nucleic_acid()
                    # Modified nucleotides (YYG, 5MC, OMG, ...) are tabulated but
                    # NOT flagged nucleic by gemmi, so they were dropped from the
                    # chain entirely - 1EHZ lost 3 residues and the backbone broke
                    # at each one (the gap then read as an over-length bond rather
                    # than as the missing residue it was). Detect the ribose
                    # structurally instead: C4' plus O4' plus C1' is a nucleotide
                    # whatever the residue is called.
                    # 🔴 ...AND ONLY INSIDE A CHAIN THAT IS ACTUALLY NUCLEIC.
                    # A ribose is not a nucleotide on its own: SAM, SAH, ATP,
                    # NAD and FAD all carry one, and a cofactor promoted this
                    # way collapses to a SINGLE position at its C4' - twenty-
                    # seven atoms drawn as one sphere, which is what
                    # "the ligand does not show up" looked like. The test was
                    # written for modified bases INSIDE an RNA chain (1EHZ's
                    # YYG, 5MC, OMG, which gemmi tabulates without flagging
                    # nucleic), and what tells those apart from a cofactor is
                    # the company they keep. src/io/parse.js has always asked a
                    # version of this - it wants a known nucleic residue AND
                    # connectivity - which is why the same file loads correctly
                    # on the website and as a sphere in a notebook.
                    if not is_nucleic and not is_protein and chain_is_nucleic:
                        has = lambda *names: any(nm in residue for nm in names)
                        if has("C4'", "C4*") and has("O4'", "O4*") and has("C1'", "C1*"):
                            is_nucleic = True

                    if is_protein:
                        if 'CA' in residue:
                            atom = residue['CA'][0]
                            coords.append(atom.pos.tolist())
                            plddts.append(atom.b_iso)
                            position_chains.append(chain.name)
                            position_types.append('P')
                            position_names.append(residue.name)
                            residue_numbers.append(residue.seqid.num)
                            position_elements.append('')
                            # ...AND THE SIDE CHAIN, when the viewer asked for
                            # it. One entry per protein position, so the
                            # browser can pair them off by index.
                            if self._capture_sidechains:
                                sidechain_atoms.append(
                                    [len(coords) - 1, residue.name,
                                     _sidechain_atoms(residue)])

                    elif is_nucleic:
                        c4_atom = None
                        if "C4'" in residue:
                            c4_atom = residue["C4'"][0]
                        elif "C4*" in residue:
                            c4_atom = residue["C4*"][0]
                        
                        if c4_atom:
                            coords.append(c4_atom.pos.tolist())
                            plddts.append(c4_atom.b_iso)
                            position_chains.append(chain.name)
                            rna_bases = ['A', 'C','G', 'U', 'RA', 'RC', 'RG', 'RU']
                            dna_bases = ['DA', 'DC', 'DG', 'DT', 'T']
                            if residue.name in rna_bases or residue.name.startswith('R'):
                                position_types.append('R')
                            elif residue.name in dna_bases or residue.name.startswith('D'):
                                position_types.append('D')
                            elif "O2'" in residue or "O2*" in residue:
                                # modified residue: the 2'-OH is what separates
                                # ribose from deoxyribose, and it is present
                                # regardless of how the base was modified
                                position_types.append('R')
                            elif "C2'" in residue or "C2*" in residue:
                                position_types.append('D')
                            else:
                                position_types.append('R') # Default to RNA
                            position_names.append(residue.name)
                            residue_numbers.append(residue.seqid.num)
                            position_elements.append('')

                    else:
                        # Ligand: use all heavy atoms - unless it is something the
                        # crystal was grown in rather than part of the molecule.
                        # See CRYSTAL_ADDITIVES.
                        if filter_additives and (residue.name in CRYSTAL_ADDITIVES
                                                 or residue.name in crowded):
                            continue
                        if load_ligands:
                            for atom in residue:
                                if atom.element.name != 'H':
                                    coords.append(atom.pos.tolist())
                                    plddts.append(atom.b_iso)
                                    position_chains.append(chain.name)
                                    position_types.append('L')
                                    position_names.append(residue.name)
                                    residue_numbers.append(residue.seqid.num)
                                    # gemmi reads the element from the file's
                                    # own column, which is the only place a
                                    # two-letter element can be read at all -
                                    # a ligand atom called CL is chlorine in
                                    # one file and a carbon in another.
                                    position_elements.append(atom.element.name.upper())
                
        return (coords, plddts, position_chains, position_types,
                position_names, residue_numbers,
                position_elements, sidechain_atoms)

    def add_contacts(self, contacts, name=None):
        """
        Add contact restraints to an object.
        
        Args:
            contacts: Either a filepath (str) to a .cst file, or a list of contact arrays.
                     Contact arrays can be:
                     - Position indices: [idx1, idx2, weight, color?]
                     - Chain+residue: [chain1, res1, chain2, res2, weight, color?]
            name (str, optional): Name of the object to add contacts to.
                                 If None, adds to the last (most recently added) object.
        
        Examples:
            # Load from file
            viewer.add_contacts("contacts.cst")
            viewer.add_contacts("contacts.cst", name="protein1")
            
            # Set programmatically
            contacts = [[10, 50, 1.0], ["A", 10, "B", 50, 0.5, {"r": 255, "g": 0, "b": 0}]]
            viewer.add_contacts(contacts)

            # Take them all off again - this REPLACES rather than appends, so
            # passing nothing is how you say "none"
            viewer.add_contacts([])

        A contact is a LINE BETWEEN TWO POSITIONS. One naming the same position
        at both ends draws nothing and is refused here by name - to colour a
        single residue use `add_pdb(..., color={"position": {i: "#hex"}})` or
        `set_color(color, position=i)`, which are a different path entirely.

        A colour may be a name or a hex string in every form, as in a .cst
        file, or the `{"r": .., "g": .., "b": ..}` the renderer reads.
        """
        # AN EMPTY LIST CLEARS. add_contacts has always REPLACED rather than
        # appended, so passing nothing is the natural way to say "none" - and
        # without it a contact could be drawn and never undrawn, from Python,
        # by any spelling. It was refused with a warning instead.
        if contacts is None or (isinstance(contacts, (list, tuple)) and not contacts):
            processed_contacts = None
        else:
            processed_contacts = self._process_contacts(contacts)
            if processed_contacts is None:
                print("Warning: No valid contacts to add.")
                return
        
        # Find target object
        if name is None:
            # Add to last object
            if not self.objects:
                print("Error: No objects available. Add a structure first.")
                return
            target_obj = self.objects[-1]
        else:
            # Find object by name
            target_obj = None
            for obj in self.objects:
                if obj.get("name") == name:
                    target_obj = obj
                    break
            if target_obj is None:
                print(f"Error: Object '{name}' not found.")
                return
        
        # Store contacts (replace existing)
        target_obj["contacts"] = processed_contacts

        # Send update if in live mode
        if self._is_live:
            self._send_incremental_update()

    def add_bonds(self, bonds, name=None):
        """
        Define explicit bonds between atoms.

        If provided, these bonds replace the default distance-based bonding (2.0 Å cutoff).
        This is useful for ligands or other structures where the automatic bonding is inaccurate.

        Args:
            bonds: A list of bond definitions. Each bond is a list/tuple of:
                   [idx1, idx2]  - Position indices (0-based) of atoms to connect

                   Example: [[0, 1], [1, 2], [2, 3]]  # Connect atoms 0-1, 1-2, 2-3
            name (str, optional): Name of the object to add bonds to.
                                 If None, adds to the last (most recently added) object.

        Examples:
            # Define explicit bonds
            viewer.add_pdb('structure.pdb')
            bonds = [
                [0, 1],   # Connect atom 0 to atom 1
                [1, 2],   # Connect atom 1 to atom 2
                [2, 3],   # Connect atom 2 to atom 3
            ]
            viewer.add_bonds(bonds)
            viewer.show()

            # ...and back to the automatic 2.0 A distance bonding these replace
            viewer.add_bonds([])
        """
        # AN EMPTY LIST CLEARS, and here it restores the automatic distance
        # bonding these replace - see add_contacts for why nothing meant
        # nothing before.
        clearing = bonds is None or (isinstance(bonds, (list, tuple)) and not bonds)

        # Validate bond format (expects list/array format [[idx1, idx2], ...])
        processed_bonds = []
        if not clearing:
            for bond in bonds:
                if isinstance(bond, (list, tuple)) and len(bond) >= 2:
                    idx1, idx2 = bond[0], bond[1]
                    if isinstance(idx1, int) and isinstance(idx2, int) and idx1 >= 0 and idx2 >= 0:
                        processed_bonds.append([idx1, idx2])

            if not processed_bonds:
                print("Warning: No valid bonds could be processed.")
                return

        # Find target object
        if name is None:
            # Add to last object
            if not self.objects:
                print("Error: No objects available. Add a structure first.")
                return
            target_obj = self.objects[-1]
        else:
            # Find object by name
            target_obj = None
            for obj in self.objects:
                if obj.get("name") == name:
                    target_obj = obj
                    break
            if target_obj is None:
                print(f"Error: Object '{name}' not found.")
                return

        # Store bonds (replace existing); None rather than [] when clearing,
        # so it reads as "unset" everywhere downstream like every other field.
        target_obj["bonds"] = processed_bonds or None

        # Send update if in live mode
        if self._is_live:
            self._send_incremental_update()

    def _get_filepath_from_pdb_id(self, pdb_id):
        """
        Checks if a PDB ID is a file. If not, and it's a 4-char code, downloads it.
        Returns the filepath.
        """
        # Check if it's a filepath that already exists
        if os.path.exists(pdb_id):
            return pdb_id

        # Check if it's a 4-character PDB code
        if len(pdb_id) == 4 and pdb_id.isalnum():
            # Try to download the CIF file from RCSB
            pdb_code = pdb_id.upper()
            url = f"https://files.rcsb.org/download/{pdb_code}.cif"
            filepath = f"{pdb_code}.cif"
            
            # Download only if it doesn't already exist
            if not os.path.exists(filepath):
                try:
                    # print(f"Downloading {pdb_code} from RCSB...")
                    urllib.request.urlretrieve(url, filepath)
                    # print(f"Saved to {filepath}")
                    return filepath
                except urllib.error.HTTPError:
                    print(f"Error: Could not download PDB ID {pdb_code} from RCSB (URL: {url}).")
                    return None
                except Exception as e:
                    print(f"An error occurred during download: {e}")
                    return None
            else:
                # File already exists, just use it
                return filepath
        
        # If it's not an existing file and not a 4-char code, it's invalid
        print(f"Error: File or PDB ID '{pdb_id}' not found.")
        return None

    def _parse_pae_json(self, pae_filepath):
        """
        Parses PAE JSON file with support for multiple formats (matching JavaScript extractPaeFromJSON).
        
        Args:
            pae_filepath (str): Path to PAE JSON file
            
        Returns:
            np.array or None: PAE matrix as numpy array, or None if parsing fails
        """
        try:
            with open(pae_filepath, 'r') as f:
                pae_data = json.load(f)
            
            # Try different PAE JSON formats (matching JavaScript extractPaeFromJSON)
            pae_matrix = None
            
            # Format 1: Direct pae array
            if isinstance(pae_data, dict) and 'pae' in pae_data and isinstance(pae_data['pae'], list):
                pae_matrix = np.array(pae_data['pae'])
            
            # Format 2: Direct predicted_aligned_error array
            elif isinstance(pae_data, dict) and 'predicted_aligned_error' in pae_data:
                if isinstance(pae_data['predicted_aligned_error'], list):
                    pae_matrix = np.array(pae_data['predicted_aligned_error'])
                # Format 3: Nested structure (AlphaFold3)
                elif isinstance(pae_data['predicted_aligned_error'], dict):
                    nested = pae_data['predicted_aligned_error']
                    if 'pae' in nested and isinstance(nested['pae'], list):
                        pae_matrix = np.array(nested['pae'])
                    elif 'predicted_aligned_error' in nested and isinstance(nested['predicted_aligned_error'], list):
                        pae_matrix = np.array(nested['predicted_aligned_error'])
            
            # Format 4: List containing dict with predicted_aligned_error (AlphaFold DB format)
            elif isinstance(pae_data, list) and len(pae_data) > 0:
                if isinstance(pae_data[0], dict) and 'predicted_aligned_error' in pae_data[0]:
                    pae_matrix = np.array(pae_data[0]['predicted_aligned_error'])
            
            if pae_matrix is not None:
                return pae_matrix
            else:
                print(f"Warning: PAE JSON file '{pae_filepath}' has an unexpected format.")
                return None
                
        except Exception as e:
            print(f"Error parsing PAE JSON '{pae_filepath}': {e}")
            return None

    def _get_filepath_from_afdb_id(self, uniprot_id, download_pae=False):
        """
        Downloads a structure from AlphaFold DB given a UniProt ID.
        Returns the (structure_filepath, pae_filepath)
        """
        uniprot_code = uniprot_id.upper()
        
        # 1. Download Structure
        struct_url = f"https://alphafold.ebi.ac.uk/files/AF-{uniprot_code}-F1-model_v6.cif"
        struct_filepath = f"AF-{uniprot_code}.cif" 

        if not os.path.exists(struct_filepath):
            try:
                urllib.request.urlretrieve(struct_url, struct_filepath)
            except urllib.error.HTTPError:
                print(f"Error: Could not download UniProt ID {uniprot_code} from AlphaFold DB (URL: {struct_url}).")
                return None, None
            except Exception as e:
                print(f"An error occurred during structure download: {e}")
                return None, None
        
        # 2. Download PAE (if requested)
        pae_filepath = None
        if download_pae:
            pae_url = f"https://alphafold.ebi.ac.uk/files/AF-{uniprot_code}-F1-predicted_aligned_error_v6.json"
            pae_filepath = f"AF-{uniprot_code}-pae.json"
            
            if not os.path.exists(pae_filepath):
                try:
                    urllib.request.urlretrieve(pae_url, pae_filepath)
                except urllib.error.HTTPError:
                    print(f"Warning: Could not download PAE data for {uniprot_code}. (URL: {pae_url})")
                    pae_filepath = None
                except Exception as e:
                    print(f"An error occurred during PAE download: {e}")
                    pae_filepath = None
                    
        return struct_filepath, pae_filepath


    def from_pdb(self, pdb_id, chains=None, name=None, align=True, use_biounit=True, biounit_name="1", load_ligands=True, filter_additives=True, contacts=None, scatter=None, color=None, ignore_ligands=None, show=None, scatter_config=None):
        """
        Loads a structure from a PDB code (downloads from RCSB if not found locally)
        and adds it to the viewer.

        Each call creates a new object (separate structure), but all structures appear
        in the same viewer window. The viewer is displayed on the first call (unless show=False).

        Args:
            pdb_id (str): 4-character PDB code or a path to a local PDB/CIF file.
            chains (list, optional): Specific chains to load. Defaults to all.
            name (str, optional): Name for the object. If not provided, uses the PDB ID.
                                  A different name will automatically create a new object.
            align (bool, optional): If True, aligns coordinates to best view. Defaults to True.
            use_biounit (bool): Build the biological assembly, which is what
                                the molecule actually is - a trimer rather than
                                one protomer. On by default, as on the website.
                                A file with no assembly records is loaded as it
                                is. False for the asymmetric unit.
            biounit_name (str): The name of the assembly to generate (default "1").
            load_ligands (bool): If True, loads ligand atoms. Defaults to True.
            filter_additives (bool): If True, leaves out buffers, cryoprotectants
                and counter-ions - what the crystal was grown in rather than what
                the molecule is. See CRYSTAL_ADDITIVES. Defaults to True.
            contacts: Optional contact restraints. Can be a filepath (str) or list of contact arrays.
            scatter: Optional scatter plot data for trajectory visualization. Can be:
                    - String: filepath to CSV file (first row = header with xlabel,ylabel; subsequent rows = x,y data)
                    - List/array: [[x1, y1], [x2, y2], ...] - one point per model/frame
            color (str, optional): Color for this structure. Can be a color mode (e.g., "chain", "plddt",
                                  "rainbow", "auto", "entropy", "deepmind") or a literal color (e.g., "red", "#ff0000").
            ignore_ligands (bool, optional): Deprecated. If provided, overrides load_ligands.
                                            If True, skips loading ligand atoms (load_ligands=False).
            show (bool, optional): If True, automatically displays the viewer after loading (default behavior).
                                  If False, suppresses auto-display (useful when viewer is managed by Grid).
                                  If None (default), auto-shows unless viewer is in live mode.
        """
        filepath = self._get_filepath_from_pdb_id(pdb_id)

        # Auto-generate name from PDB ID if not provided
        if name is None and len(pdb_id) == 4 and pdb_id.isalnum():
            name = pdb_id.upper()

        # Backward compatibility for ignore_ligands
        if ignore_ligands is not None:
            load_ligands = not ignore_ligands

        if filepath:
            # Delegate to add_pdb for consistent handling
            self.add_pdb(
                filepath,
                chains=chains,
                name=name,
                paes=None,
                align=align,
                use_biounit=use_biounit,
                biounit_name=biounit_name,
                load_ligands=load_ligands,
                filter_additives=filter_additives,
                contacts=contacts,
                scatter=scatter,
                color=color,
                scatter_config=scatter_config,
            )

            # Determine whether to auto-show (mirror add_pdb + show sequence)
            if show is True or (show is None and not self._is_live
                                and not self._managed):
                self.show()
        else:
            print(f"Could not load structure for '{pdb_id}'.")

    def from_afdb(self, uniprot_id, chains=None, name=None, align=True, use_biounit=True, biounit_name="1", load_ligands=True, scatter=None, color=None, show=None):
        """
        Loads a structure from an AlphaFold DB UniProt ID (downloads from EBI)
        and adds it to the viewer.

        Each call creates a new object (separate structure), but all structures appear
        in the same viewer window. The viewer is displayed on the first call (unless show=False).

        If `pae=True` was set in the `view()` constructor, this will also
        download and display the PAE matrix.

        Args:
            uniprot_id (str): UniProt accession code (e.g., "P0A8I3").
            chains (list, optional): Specific chains to load. Defaults to all.
            name (str, optional): Name for the object. If not provided, uses the UniProt ID.
                                  A different name will automatically create a new object.
            align (bool, optional): If True, aligns coordinates to best view. Defaults to True.
            use_biounit (bool): Build the biological assembly, which is what
                                the molecule actually is - a trimer rather than
                                one protomer. On by default, as on the website.
                                A file with no assembly records is loaded as it
                                is. False for the asymmetric unit.
            biounit_name (str): The name of the assembly to generate (default "1").
            load_ligands (bool): If True, loads ligand atoms. Defaults to True.
            filter_additives (bool): If True, leaves out buffers, cryoprotectants
                and counter-ions - what the crystal was grown in rather than what
                the molecule is. See CRYSTAL_ADDITIVES. Defaults to True.
            scatter: Optional scatter plot data for trajectory visualization. Can be:
                    - String: filepath to CSV file (first row = header with xlabel,ylabel; subsequent rows = x,y data)
                    - List/array: [[x1, y1], [x2, y2], ...] - one point per model/frame
            color (str, optional): Color for this structure. Can be a literal color (e.g., "red", "#ff0000") or a color mode
                                  (e.g., "chain", "plddt", "rainbow", "auto", "entropy", "deepmind").
            show (bool, optional): If True, automatically displays the viewer after loading (default behavior).
                                  If False, suppresses auto-display (useful when viewer is managed by Grid).
                                  If None (default), auto-shows unless viewer is in live mode.
        """

        # Auto-generate name from UniProt ID if not provided
        if name is None:
            name = uniprot_id.upper()

        # --- Download structure and (maybe) PAE ---
        struct_filepath, pae_filepath = self._get_filepath_from_afdb_id(uniprot_id, download_pae=self.config["heatmap"]["enabled"])

        if not struct_filepath:
             print(f"Could not load structure for '{uniprot_id}'.")
             return

        # --- Parse PAE if downloaded ---
        pae_matrix = None
        if pae_filepath:
            pae_matrix = self._parse_pae_json(pae_filepath)

        # --- Add PDB (and PAE if loaded) ---
        if struct_filepath:
            self.add_pdb(struct_filepath, chains=chains,
                name=name, paes=[pae_matrix] if pae_matrix is not None else None, align=align,
                use_biounit=use_biounit, biounit_name=biounit_name,
                load_ligands=load_ligands, scatter=scatter, color=color)

            # Determine whether to auto-show
            # show=True: always show
            # show=False: never show
            # show=None (default): show if not in live mode
            if show is True:
                self.show()
            elif show is None and not self._is_live and not self._managed:
                self.show()
        

    def _mark_published(self):
        """
        THE VIEWER IS NOW ON THE PAGE: everything it already holds has been
        delivered, and anything added from here is an incremental update.

        Two callers, and they are the two ways a viewer reaches a notebook:
        show()'s static branch, and Grid.show(), which lays several out
        together and emits their HTML itself. The grid used to say this by
        setting _is_live BEFORE collecting - which also made every add()
        during collection emit an update to a page that did not exist yet.
        Four viewers came to twenty-seven of them, twenty from one NMR
        ensemble, each an empty output element in the notebook.
        """
        self._managed = False
        self._is_live = True
        # Mark existing frames/metadata as already sent so later incremental
        # updates (e.g., add_contacts) don't resend full frames.
        self._sent_frame_count = {}
        self._sent_metadata = {}
        for obj in self.objects:
            obj_name = obj.get("name", "")
            if not obj_name:
                continue
            self._sent_frame_count[obj_name] = len(obj.get("frames", []))
            current_metadata = self._object_metadata(obj)
            if current_metadata:
                self._sent_metadata[obj_name] = copy.deepcopy(current_metadata)

    def show(self):
        """
        Displays the viewer.

        - If called *before* adding data, it creates an empty "live" viewer
          that will be dynamically updated.

        - If called *after* adding data, it creates a final, 100% static
          viewer that is persistent in the notebook.

        - If already displayed (live), subsequent calls are ignored.
        """

        if self._is_live:
            return  # Already displayed, don't create a duplicate

        # Check if we have any objects with actual frames
        has_frames = any(obj.get("frames") for obj in self.objects)
        
        if not has_frames:
            # --- "Go Live" Mode ---
            # .show() was called *before* .add() (or objects exist but are empty)
            # Pass objects to populate initial config (like scatter_config) even without frames
            html_to_display = self._display_viewer(static_data=self.objects if self.objects else None)
            self._display_html(html_to_display)
            self._is_live = True
        else:
            # --- "Publish Static" Mode ---
            # .show() was called *after* .add()
            # We set pure_static=False to enable hybrid mode (static + live)
            html_to_display = self._display_viewer(static_data=self.objects)
            self._display_html(html_to_display)
            self._mark_published()

        # Reset data display ID for new viewer
        self._data_display_id = None

        # Note: Mailbox handle (for persistence=False) is created lazily on first add/replace

    def _detect_redundant_fields(self, frames):
        """
        Detect fields that are identical across all frames.
        Returns dict of field_name: value for redundant fields.
        """
        if not frames or len(frames) == 0:
            return {}
        
        redundant = {}
        for field in ['chains', 'position_types', 'bonds']:
            # Skip if not present in any frame
            if not any(field in frame and frame[field] is not None for frame in frames):
                continue
            
            # Get first non-None value
            first_value = None
            for frame in frames:
                if field in frame and frame[field] is not None:
                    first_value = frame[field]
                    break
            
            if first_value is None:
                continue
            
            # Check if all frames have same value (or are missing/None)
            if all(
                (field in frame and frame[field] == first_value) or 
                (field not in frame or frame[field] is None)
                for frame in frames
            ):
                redundant[field] = first_value
        
        return redundant

    def add_plugin(self, name, payload, object=None, frame=None, options=None,
                   version=None, api_version=None):
        """Give plugin ``name`` a JSON payload to draw from.

        The plugin defines the payload's schema; py2Dmol only carries it - in
        the generated page, and through ``save_state`` / ``load_state``, where
        it is kept even by a process that has never heard of the plugin. It
        lives on the VIEWER, not on an object, and is sent with ``show()``; on
        a viewer already on the page it is sent at once, with the plugin's
        JavaScript if the page does not have it yet. Every style draws it.

        Args:
            name (str): the plugin. Its JavaScript comes from ``register_plugin``
                or ships with py2Dmol.
            payload: anything ``json.dumps`` takes (no NaN, no sets).
            object (str, optional): the object the payload belongs to, as
                ``add_contacts`` binds. None: whatever is drawn.
            frame (int, optional): the frame it belongs to. None: every frame.
            options (dict, optional): plugin options, merged over earlier ones.
            version (str, optional): the plugin version this payload was made for.
            api_version (int, optional): the plugin API version it was made for.

        Returns:
            view: self, so calls chain.
        """
        _check_plugin_name(name)
        # EVERY ARGUMENT IS CHECKED BEFORE ANYTHING IS STORED, so a refusal leaves
        # no half-made entry behind. A bool is an int in Python and is not a frame.
        if object is not None and not isinstance(object, str):
            raise TypeError("add_plugin: object must be an object NAME (str) or None, not %r" % (object,))
        if frame is not None and (isinstance(frame, bool) or not isinstance(frame, int)):
            raise TypeError("add_plugin: frame must be an int or None, not %r" % (frame,))
        if api_version is not None and (isinstance(api_version, bool) or not isinstance(api_version, int)):
            raise TypeError("add_plugin: api_version must be an int or None, not %r" % (api_version,))
        if version is not None and not isinstance(version, str):
            raise TypeError("add_plugin: version must be a str or None, not %r" % (version,))
        try:
            # a COPY, through JSON: the caller may go on editing its own dict,
            # and what is stored is exactly what will round-trip
            payload = json.loads(json.dumps(payload, allow_nan=False))
            options = json.loads(json.dumps(options or {}, allow_nan=False))
        except ValueError as e:
            raise ValueError("add_plugin(%r): the payload must be JSON (%s)" % (name, e)) from None
        except TypeError as e:
            raise TypeError("add_plugin(%r): the payload must be JSON (%s)" % (name, e)) from None
        p = self._plugins.setdefault(name, {
            "version": version, "apiVersion": api_version, "options": {}, "payloads": []})
        if version is not None:
            p["version"] = version
        if api_version is not None:
            p["apiVersion"] = api_version
        p["payloads"].append({"object": object, "frame": frame, "payload": payload})
        p["options"].update(options)
        if self._is_live:
            self._send_incremental_update()
        return self

    def set_plugin_option(self, name, key, value):
        """Set one option of plugin ``name`` (it must have a payload already).
        On a viewer already on the page the option is sent at once, without
        re-sending the payloads."""
        if name not in self._plugins:
            raise KeyError("no payload for plugin %r has been added - call"
                           " add_plugin first" % (name,))
        try:
            value = json.loads(json.dumps(value, allow_nan=False))
        except (TypeError, ValueError) as e:
            raise type(e)("set_plugin_option(%r, %r): the value must be JSON (%s)"
                          % (name, key, e)) from None
        self._plugins[name]["options"][key] = value
        if self._is_live:
            self._send_incremental_update()
        return self

    def _plugin_delta(self):
        """What the page does not have yet: {name: entry} for every plugin whose
        payload changed since the last send. An entry whose payloads are what
        the page holds carries no `payloads` key - the browser keeps its own -
        so dragging an option does not re-send a mesh; one whose payloads only
        GREW carries the new ones and `payloads_from`, the count the page
        already has, so a loop of add_plugin calls costs each call its own
        payload rather than every payload before it. The JavaScript travels as
        `source` when the page has not had this source - the first time, or
        after register_plugin was given new code - because in Colab every
        output is its own iframe and a <script> beside the update would run in
        the wrong document."""
        out = {}
        for name, cur in self._plugins.items():
            sent = self._sent_plugins.get(name)
            if sent == cur:
                continue
            entry = {"version": cur.get("version"), "apiVersion": cur.get("apiVersion"),
                     "options": copy.deepcopy(cur.get("options") or {})}
            now = cur.get("payloads") or []
            had = (sent or {}).get("payloads")
            if had is None or had != now:
                k = len(had) if had is not None and now[:len(had)] == had else 0
                entry["payloads"] = copy.deepcopy(now[k:])
                if k:
                    entry["payloads_from"] = k
            src = _PLUGIN_SOURCES.get(name)
            if src is not None and self._sent_plugin_sources.get(name) != src[0]:
                entry["source"] = src[0]
                self._sent_plugin_sources[name] = src[0]
            out[name] = entry
            # a payload is never edited once appended, so the record shares
            # them rather than copying every payload on every call
            self._sent_plugins[name] = dict(cur, payloads=list(now),
                                            options=copy.deepcopy(cur.get("options") or {}))
        return out

    def save_state(self, filepath):
        """
        Saves the current viewer state (objects, frames, viewer settings, selection) to a JSON file.

        Args:
            filepath (str): Path to save the state file.
        """
        # Create directory if it doesn't exist
        try:
            dir_path = os.path.dirname(filepath) if os.path.dirname(filepath) else '.'
            os.makedirs(dir_path, exist_ok=True)
        except OSError as e:
            print(f"Error: Could not create directory for state file: {e}")
            return
        
        # Collect all objects
        objects = []
        for obj in self.objects:
            frames = []
            for frame in obj["frames"]:
                frame_data = {}

                # Round coordinates to 2 decimal places
                frame_data["coords"] = [[round(c, 2) for c in coord] for coord in frame["coords"]]

                # Round pLDDT to integers
                if "plddts" in frame:
                    frame_data["plddts"] = [round(p) for p in frame["plddts"]]

                # Copy other fields
                for key in ["chains", "position_types", "position_names", "residue_numbers",
                             "position_elements", "bonds", "scatter", "color", "pae"]:
                    if key in frame:
                        frame_data[key] = frame[key]

                frames.append(frame_data)
            
            # Detect redundant fields (same across all frames)
            redundant_fields = self._detect_redundant_fields(frames)
            
            # Remove redundant fields from frames (only if identical)
            for frame in frames:
                for field in redundant_fields:
                    if field in frame and frame[field] == redundant_fields[field]:
                        del frame[field]
            
            # Create object with redundant fields at object level
            obj_to_serialize = {
                "name": obj["name"],
                "frames": frames
            }
            # Add redundant fields to object level (only if detected)
            obj_to_serialize.update(redundant_fields)

            # Add object-level data if present
            if "contacts" in obj and obj["contacts"]:
                obj_to_serialize["contacts"] = obj["contacts"]
            if "bonds" in obj and obj["bonds"]:
                obj_to_serialize["bonds"] = obj["bonds"]
            # Object-level colour overrides (set_color with chain=/position=).
            # load_state has always read this back; the save side simply never
            # wrote it, so a manually coloured structure came back plain.
            if obj.get("color") is not None:
                obj_to_serialize["color"] = obj["color"]
            # ... and secondary-structure overrides (set_ss), same reasoning.
            if obj.get("sse"):
                obj_to_serialize["sse"] = {
                    str(k): v for k, v in obj["sse"].items()
                }
            if obj.get("pairs"):
                obj_to_serialize["pairs"] = {
                    str(k): v for k, v in obj["pairs"].items()
                }
            # ...and the ghosting, which src/core/objstate.js declares as
            # per-object state with `json: 'opacity'` - so a session written by
            # the PAGE carries it and one written here has to as well, or the
            # two disagree about what a session is.
            if obj.get("opacity"):
                obj_to_serialize["opacity"] = {
                    str(k): v for k, v in obj["opacity"].items()
                }
            # ...and the frame policy, which objstate.js declares with
            # `json: 'frame_policy'` - so by the same argument as the ghosting
            # above, a session written here carries what one written by the
            # page carries.
            if obj.get("frame_policy"):
                obj_to_serialize["frame_policy"] = obj["frame_policy"]
            # Add scatter_config and scatter_metadata if present
            if "scatter_config" in obj and obj["scatter_config"] is not None:
                obj_to_serialize["scatter_config"] = obj["scatter_config"]
            if "scatter_metadata" in obj and obj["scatter_metadata"] is not None:
                obj_to_serialize["scatter_metadata"] = obj["scatter_metadata"]
            objects.append(obj_to_serialize)
        
        # Create state object with nested config.
        #
        # THE ENVELOPE MATCHES THE WEB APP'S. Both sides wrote "version": "2.0"
        # while disagreeing about what was in it - this side wrote
        # `current_object`, the web wrote `viewer_state` and
        # `selections_by_object`, and neither read the other's - so a file saved
        # in one opened in the other with its settings quietly reset. The keys
        # are the union now, and each side reads what it understands.
        #
        # `viewer_state` is derived from the config rather than held separately:
        # this side has no camera of its own to record (no rotation or zoom in
        # DEFAULT_CONFIG), so what it can supply is the render settings, and
        # that is what stops a Python-saved session opening as a grey tube.
        rendering = self.config.get("rendering", {})
        color_cfg = self.config.get("color", {})
        viewer_state = {
            "current_object_name": self.objects[-1]["name"] if self.objects else None,
            "color_mode": color_cfg.get("mode"),
            "colorblind_mode": color_cfg.get("colorblind"),
        }
        for cfg_key, state_key in _RENDER_STATE_KEYS:
            viewer_state[state_key] = rendering.get(cfg_key)
        state_data = {
            "version": "2.0",  # Version for nested config format
            "config": self.config,  # Save nested config directly
            "objects": objects,
            "current_object": self.objects[-1]["name"] if self.objects else None,
            "viewer_state": viewer_state,
        }
        # PLUGIN PAYLOADS, viewer level, and ONLY when there are any, so a state
        # file from a viewer with none is byte-identical to what it was.
        if self._plugins:
            state_data["plugins"] = copy.deepcopy(self._plugins)

        # Write to file
        with open(filepath, 'w') as f:
            json.dump(state_data, f, indent=2)
        
        print(f"State saved to {filepath}")

    def load_state(self, filepath):
        """
        Loads a saved viewer state from a JSON file.

        Args:
            filepath (str): Path to the state file to load.
        """
        try:
            with open(filepath, 'r') as f:
                state_data = json.load(f)
        except FileNotFoundError:
            print(f"Error: State file '{filepath}' not found.")
            return
        except json.JSONDecodeError:
            print(f"Error: State file '{filepath}' is not valid JSON.")
            return
        
        # Clear existing objects
        self.objects = []
        self._current_object_data = None
        
        # Restore objects
        if "objects" in state_data and isinstance(state_data["objects"], list):
            for obj_data in state_data["objects"]:
                if not obj_data.get("name") or not obj_data.get("frames"):
                    print(f"Warning: Skipping invalid object in state file: {obj_data}")
                    continue
                
                # Get object-level defaults (may be None)
                obj_chains = obj_data.get("chains")
                obj_position_types = obj_data.get("position_types")
                
                self.new_obj(obj_data["name"], scatter_config=obj_data.get("scatter_config"))
                
                for frame_data in obj_data["frames"]:
                    # Convert frame data to numpy arrays
                    coords = np.array(frame_data.get("coords", []))

                    if len(coords) == 0:
                        print(f"Warning: Skipping frame with no coordinates")
                        continue

                    # Frame-level data takes precedence over object-level
                    chains = frame_data.get("chains") if "chains" in frame_data else obj_chains
                    position_types = frame_data.get("position_types") if "position_types" in frame_data else obj_position_types
                    plddts = np.array(frame_data["plddts"]) if "plddts" in frame_data else None
                    position_names = frame_data.get("position_names")
                    residue_numbers = frame_data.get("residue_numbers")
                    position_elements = frame_data.get("position_elements")
                    pae = np.array(frame_data["pae"]) if "pae" in frame_data else None
                    scatter = frame_data.get("scatter")  # Load scatter data [x, y]
                    bonds = frame_data.get("bonds")
                    color = frame_data.get("color")  # Extract frame-level color if present

                    # add() will apply defaults for None values
                    self.add(
                        coords,
                        plddts if plddts is not None and len(plddts) > 0 else None,
                        chains,
                        position_types,
                        pae=pae,
                        scatter=scatter,
                        name=None,
                        align=False,  # Don't re-align loaded data
                        position_names=position_names,
                        residue_numbers=residue_numbers,
                        position_elements=position_elements,
                        bonds=bonds,
                        color=color  # Pass frame-level color to add()
                    )
                
                # Restore object-level data
                if "contacts" in obj_data:
                    self.objects[-1]["contacts"] = obj_data["contacts"]
                if "bonds" in obj_data:
                    self.objects[-1]["bonds"] = obj_data["bonds"]
                if "color" in obj_data:
                    self.objects[-1]["color"] = obj_data["color"]
                if obj_data.get("sse"):
                    # keys come back from JSON as strings; set_ss works in ints
                    self.objects[-1]["sse"] = {
                        int(k): v for k, v in obj_data["sse"].items()
                    }
                if obj_data.get("pairs"):
                    self.objects[-1]["pairs"] = {
                        int(k): int(v) for k, v in obj_data["pairs"].items()
                    }
                if obj_data.get("opacity"):
                    self.objects[-1]["opacity"] = {
                        int(k): float(v) for k, v in obj_data["opacity"].items()
                    }
                if obj_data.get("frame_policy"):
                    self.objects[-1]["frame_policy"] = obj_data["frame_policy"]
                # Restore scatter config (prefer scatter_config, but accept legacy scatter_metadata)
                scatter_cfg = obj_data.get("scatter_config")
                if not scatter_cfg and obj_data.get("scatter_metadata"):
                    scatter_cfg = obj_data["scatter_metadata"]
                if scatter_cfg:
                    self.objects[-1]["scatter_config"] = scatter_cfg
        
        # Restore config (v2.0 nested format only)
        if "config" in state_data:
            self.config = state_data["config"]
            # ...AND WHAT BELONGS TO THE VIEWER, back into the fields the
            # config is WRITTEN FROM. _display_viewer rebuilds `clip` and
            # `shown_objects` out of _clip and _shown_objects on the way out
            # and pops whatever it does not find there - so a saved slab or a
            # saved set of objects was restored into the config here and
            # thrown away again at the next show(). `multi` needs nothing: it
            # is read from the config and re-resolved against the objects that
            # exist, which is what a standing instruction should do.
            self._clip = self.config.get("clip")
            self._shown_objects = self.config.get("shown_objects")
            # ...and a file written before the slots were numbered says
            # {"big": ..., "small": ...}, which is read and rewritten as a list.
            self._slots = _normalize_slots(self.config.get("slots"))
            # ...and the side chains, which are written from _sidechains and
            # so would be popped at the next show() exactly like the two above.
            self._sidechains = self.config.get("sidechains") or []
            self._sent_sidechains = 0
            # Normalise the style, which used to name three things. A state
            # written when "richardson" was a style would otherwise be read as
            # "tube" (the only non-cartoon value) and render as the wrong thing
            # silently. Not a compatibility layer - just three lines so a stale
            # file fails visibly or correctly rather than quietly.
            rend = self.config.setdefault("rendering", {})
            if rend.get("style") == "richardson":
                rend["style"] = "cartoon"
                rend.setdefault("preset", "richardson")
            elif rend.get("style") == "ribbon":
                rend["style"] = "tube"

        # A file written by the WEB APP carries its live settings in
        # `viewer_state`. It also syncs them into `config` before saving, so
        # these normally agree - but a file written by an older build, or by
        # anything that fills one and not the other, would come back on the
        # values the session STARTED with rather than the ones it was showing.
        # viewer_state is the live record, so it wins where it says anything.
        vs = state_data.get("viewer_state")
        if isinstance(vs, dict):
            rend = self.config.setdefault("rendering", {})
            color_cfg = self.config.setdefault("color", {})
            for cfg_key, state_key in _RENDER_STATE_KEYS:
                if vs.get(state_key) is not None:
                    rend[cfg_key] = vs[state_key]
            if vs.get("color_mode") is not None:
                color_cfg["mode"] = vs["color_mode"]
            if vs.get("colorblind_mode") is not None:
                color_cfg["colorblind"] = vs["colorblind_mode"]
        
        # PLUGIN PAYLOADS come back VERBATIM, whether or not this process knows the
        # plugin: a state file is a document, and loading it in a session that
        # lacks a plugin must not quietly destroy that plugin's data. One warning
        # for the unknown ones, naming them.
        self._plugins = {}
        plugs = state_data.get("plugins")
        if isinstance(plugs, dict):
            for pname, pdata in plugs.items():
                self._plugins[pname] = copy.deepcopy(pdata)
            unknown = sorted(n for n in self._plugins if n not in _known_plugin_names())
            if unknown:
                import warnings
                warnings.warn(
                    "state file carries payloads for plugin%s %s, which %s not"
                    " registered in this process (py2Dmol.register_plugin); %s kept"
                    " as-is and written back by save_state(), but nothing will draw"
                    " them until the plugin is registered" % (
                        "s" if len(unknown) > 1 else "",
                        ", ".join(repr(n) for n in unknown),
                        "are" if len(unknown) > 1 else "is",
                        "they are" if len(unknown) > 1 else "it is"),
                    stacklevel=2)

        # State loaded - user must call show() to display
        if not self.objects:
            print("Warning: No objects loaded from state file.")

    # --- STANDALONE EXPORT ------------------------------------------------
    #
    # 🔴 A FILE IS NOT A PAGE WITH A LENDER, AND ASSUMING IT IS DREW NOTHING.
    # Library sharing is right for a notebook - the first show() of a session
    # writes the bundle and every later one writes a two-line request for it,
    # which is what stops a document carrying twenty copies. It is decided per
    # KERNEL: `_LENT_BUNDLE` records that this process has already lent, so the
    # second view() in the same process writes a request whoever reads it.
    #
    # Capture those four viewers into four separate .html files and three of
    # them ask a page that has no lender on it. Nothing errors - the bootstrap
    # waits for `initializePy2DmolViewer` to appear and it never does - so the
    # file opens blank, and the only way anyone found out was opening it.
    # Reported from a conference-talk build: three of four exports blank, and
    # the caller's repair was to reach past the public API for
    # `_share_library = False`, which is exactly the flag this should never
    # have made them find.
    #
    # So: an export path that never borrows. to_html() and save_html() set the
    # flag off for the duration of the call whatever the viewer was doing, and
    # a live viewer stays live afterwards.

    def to_html(self, title=None, bundle='inline'):
        """The viewer as a complete HTML document that opens on its own.

        Args:
            title (str, optional): the document's <title>.
            bundle (str): where the renderer comes from.
                'inline'   - written into the file (default). One file, and it
                             works from a file:// URL with no server.
                'external' - referenced as <script src="py2Dmol-<hash>.min.js">,
                             which save_html() writes beside the page. Several
                             exports on one page then share one download
                             instead of carrying 1.8 MB of library each.
                Any other string is used as the src verbatim, for a bundle the
                caller is hosting themselves.

        Returns:
            str: the document.

        🔴 THE EXTERNAL NAME CARRIES THE BUNDLE'S HASH, and that is the guard
        rather than a decoration. A page referencing a library that has since
        been rebuilt is the failure #2 of the same report describes - today's
        payload drawn by yesterday's renderer, silently missing whatever the
        two disagree about. A hashed name cannot be stale: it is either there
        or it is a 404, and the loader below turns the 404 into a sentence in
        the box instead of an empty one.
        """
        if not self.objects:
            print("Warning: exporting a viewer with nothing added to it.")
        was_sharing, was_live = self._share_library, self._is_live
        self._share_library = False
        self._is_live = False
        try:
            if bundle == 'inline':
                body = self._display_viewer(static_data=self.objects)
                head = ''
            else:
                body = self._display_viewer(static_data=self.objects,
                                            include_libs=False)
                src = self._bundle_filename() if bundle == 'external' else bundle
                head = '<script src="' + src + '"></script>\n'
        finally:
            self._share_library, self._is_live = was_sharing, was_live
        name = title or (self.objects[0]["name"] if self.objects else 'py2Dmol')
        return ('<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
                '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
                '<title>' + _html_escape(str(name)) + '</title>\n' + head
                + '</head>\n<body style="margin:0">\n' + body
                + '\n' + _missing_library_js(head) + '</body>\n</html>\n')

    def _bundle_filename(self):
        """`py2Dmol-<12 hex>.min.js` - the name IS the content hash. See to_html."""
        return 'py2Dmol-' + _share_key(_EXPORT_BUNDLE).rsplit('@', 1)[1] + '.min.js'

    def save_html(self, filepath, title=None, bundle='inline'):
        """Write to_html() to a file, and the external bundle beside it if asked.

        Args:
            filepath (str): where to write the page.
            title (str, optional): the document's <title>.
            bundle (str): as to_html(). 'external' also writes
                `py2Dmol-<hash>.min.js` into the same directory, skipping it if
                a file of that name is already there - the name is a content
                hash, so one that exists has the right bytes in it.

        Returns:
            str: the path written.
        """
        directory = os.path.dirname(os.path.abspath(filepath))
        os.makedirs(directory, exist_ok=True)
        html = self.to_html(title=title, bundle=bundle)
        with open(filepath, 'w', encoding='utf-8') as fh:
            fh.write(html)
        if bundle == 'external':
            beside = os.path.join(directory, self._bundle_filename())
            if not os.path.exists(beside):
                with open(beside, 'w', encoding='utf-8') as fh:
                    fh.write(_resource_text(_EXPORT_BUNDLE))
        return filepath
