"""Shared third-party imports for implementation modules."""
from __future__ import annotations

import json
import logging
import math
import os
import queue
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable

if os.name == "nt" and not os.environ.get("SystemDrive"):
    os.environ["SystemDrive"] = Path(os.environ.get("SystemRoot", r"C:\Windows")).drive or "C:"

import numpy as np
import pyvisa
try:
    import paramiko
except ImportError:
    paramiko = None
try:
    import serial
    from serial.tools import list_ports as serial_list_ports
except ImportError:
    serial = None
    serial_list_ports = None
import matplotlib
matplotlib.use("Agg")
matplotlib.rcParams["agg.path.chunksize"] = 20_000
from matplotlib import pyplot as plt
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.widgets import SpanSelector
import tkinter as tk
from tkinter import filedialog, messagebox, ttk, font as tkfont
from openpyxl import Workbook, load_workbook
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Font, PatternFill, Border, Side
from openpyxl.utils import get_column_letter
