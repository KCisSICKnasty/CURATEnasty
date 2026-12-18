"""Downloader+ (Custom Resilient Downloader) plugin for Mod Organizer 2."""

from __future__ import annotations

from .custom_download_manager import CustomDownloadManagerPlugin


def createPlugin():
    return CustomDownloadManagerPlugin()
