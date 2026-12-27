"""Streamlit Community Cloud entry point."""
import os
import sys
from pathlib import Path

import streamlit as st

root = str(Path(__file__).resolve().parent)
if root not in sys.path:
    sys.path.insert(0, root)

from cloud_runtime import ensure_services

try:
    cloud_key = st.secrets.get("GROQ_API_KEY", "")
except FileNotFoundError:
    cloud_key = ""
if cloud_key:
    os.environ["GROQ_API_KEY"] = str(cloud_key)

try:
    ensure_services()
except RuntimeError:
    st.error("The demo services could not start. Please reboot the app or check the deployment logs.")
    st.stop()

from frontend.app import main

main()
