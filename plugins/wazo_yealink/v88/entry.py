# Copyright 2026 The Wazo Authors  (see the AUTHORS file)
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from typing import TypedDict

    from .common import BaseYealinkPgAssociator, BaseYealinkPlugin  # noqa: F401

    class CommonGlobalsDict(TypedDict):
        BaseYealinkPlugin: type[BaseYealinkPlugin]
        BaseYealinkPgAssociator: type[BaseYealinkPgAssociator]


common_globals: CommonGlobalsDict = {}  # type: ignore[typeddict-item]
execfile_('common.py', common_globals)  # type: ignore[name-defined]


# Handset firmwares, by over_the_air.url.<key> parameter. The W71H and W74H have no
# dedicated parameter: they use the generic over_the_air.url.1 to .50.
HANDSETS_FW = {
    '1': 'W71H-120.88.0.15.rom',
    '2': 'W74H-119.88.0.15.rom',
    'w56h': 'W56H-61.88.0.15.rom',
    'w57r': 'W57R-118.88.0.15.rom',
    'w59r': 'W59R-115.88.0.15.rom',
    'w59r_pro': 'W59R_PRO-121.88.0.15.rom',
    'w73h': 'W73H-116.88.0.15.rom',
    'w78h': 'W78H-16.88.0.15.rom',
}

# $PN is replaced by the device with its product name: a W75, W80 or W90 can be either
# a base (B) or a DECT manager (DM), and each role has its own firmware.
MODEL_INFO = {
    'W70B': {
        'version': '146.88.0.10',
        'firmware': 'W70B-146.88.0.10.rom',
        'handsets_fw': HANDSETS_FW,
    },
    'W75B': {
        'version': '175.88.0.25',
        'firmware': '$PN-175.88.0.25.rom',
        'handsets_fw': HANDSETS_FW,
    },
    'W75DM': {
        'version': '175.88.0.25',
        'firmware': '$PN-175.88.0.25.rom',
        'handsets_fw': HANDSETS_FW,
    },
    'W80B': {
        'version': '103.88.0.25',
        'firmware': '$PN-103.88.0.25.rom',
        'handsets_fw': HANDSETS_FW,
    },
    'W80DM': {
        'version': '103.88.0.25',
        'firmware': '$PN-103.88.0.25.rom',
        'handsets_fw': HANDSETS_FW,
    },
    'W90B': {
        'version': '130.88.0.25',
        'firmware': '$PN-130.88.0.25.rom',
        'handsets_fw': HANDSETS_FW,
    },
    'W90DM': {
        'version': '130.88.0.25',
        'firmware': '$PN-130.88.0.25.rom',
        'handsets_fw': HANDSETS_FW,
    },
}


class YealinkPlugin(common_globals['BaseYealinkPlugin']):  # type: ignore[valid-type,misc]
    IS_PLUGIN = True

    pg_associator = common_globals['BaseYealinkPgAssociator'](MODEL_INFO)

    # Yealink plugin specific stuff

    _MODEL_INFO = MODEL_INFO
