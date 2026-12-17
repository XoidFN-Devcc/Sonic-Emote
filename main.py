import warnings
from cryptography.utils import CryptographyDeprecationWarning
warnings.filterwarnings("ignore", category=CryptographyDeprecationWarning)

import os
import sys
import time
import copy
import json
import uuid
import signal
import asyncio
import logging
import ssl
import ctypes
import atexit
from datetime import datetime, timezone
from pathlib import Path
from threading import Thread
from urllib.parse import parse_qs, urlsplit

import ctypes.wintypes as wt

try:
    import win32api
except ImportError:
    win32api = None

if sys.stdout is None:
    sys.stdout = open(os.devnull, 'w')
if sys.stderr is None:
    sys.stderr = open(os.devnull, 'w')
if sys.stdin is None:
    sys.stdin = open(os.devnull, 'r')

try:
    from mitmproxy import http
    from mitmproxy.tools.dump import DumpMaster
    from mitmproxy import options
    from mitmproxy.certs import CertStore
except ImportError:
    sys.exit(1)

try:
    import psutil
    import winreg
    import subprocess
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes
except ImportError:
    sys.exit(1)

def is_frozen():
    return getattr(sys, 'frozen', False)

def app_dir():
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent

def resource_dir():
    if is_frozen():
        meipass = getattr(sys, '_MEIPASS', None)
        if meipass:
            return Path(meipass)
    return app_dir()

def _dedupe(paths):
    seen = set()
    result = []
    for path in paths:
        resolved = path.resolve() if path.exists() else path.absolute()
        key = str(resolved).lower()
        if key not in seen:
            seen.add(key)
            result.append(path)
    return result

def data_candidates(filename):
    name = Path(filename)
    if name.is_absolute():
        return [name]
    candidates = [app_dir() / name]
    if is_frozen():
        candidates.append(Path.cwd() / name)
        candidates.append(resource_dir() / name)
    else:
        candidates.append(Path.cwd() / name)
    return _dedupe(candidates)

def find_data_file(filename):
    for path in data_candidates(filename):
        if path.is_file():
            return path
    filename_lower = filename.lower()
    for path in data_candidates(filename):
        if path.name.lower() == filename_lower and path.is_file():
            return path
    for candidate in data_candidates(filename):
        parent = candidate.parent
        if parent.is_dir():
            for file in parent.iterdir():
                if file.is_file() and file.name.lower() == filename_lower:
                    return file
    return None

def data_path(filename):
    found = find_data_file(filename)
    if found is not None:
        return found
    return data_candidates(filename)[0]

def write_path(filename):
    name = Path(filename)
    if name.is_absolute():
        return name
    return app_dir() / name

def is_fortnite_agent(func):
    def wrapper(self, flow: http.HTTPFlow):
        user_agent = flow.request.headers.get("User-Agent", "")
        url_lower = flow.request.pretty_url.lower()
        fortnite_indicators = [
            "Fortnite" in user_agent,
            "EpicGamesLauncher" in user_agent,
            "FortniteClient" in user_agent,
            "epicgames" in url_lower,
            "fortnite" in url_lower,
            "epicgames.com" in url_lower,
            "cloudstorage" in url_lower,
            "api.cloudstorage" in url_lower
        ]
        if any(fortnite_indicators):
            return func(self, flow)
        else:
            return
    return wrapper

PROXY_HOST = "127.0.0.1"
PROXY_PORT = 1942

DefaultGame = r"""[/Script/FortniteGame.FortGlobals]
bAllowLogout=true
bIgnoreItemOwnership=true

[/Script/FortniteGame.FortOnlineAccount]
bEnableEulaCheck=false
bShouldCheckIfPlatformAllowed=false
bDisableInventoryValidation=true

[Core.Log.V2]
LogScheduledEvents=NoLogging
LogSparksSongCatalog=NoLogging
LogPrtm=NoLogging
LogIastreaming=NoLogging
LogFortCreativeDiscovery=NoLogging
LogQoservices=NoLogging
LogFortUIContainer=NoLogging
LogFortMemoryCache=NoLogging

[/Script/FortniteGame.FortLinksMatchmakingConfig]
!LinkTypeMatchmakingServicePercentChance=ClearArray
+LinkTypeMatchmakingServicePercentChance=(LinkType="valkyrie:application", PercentChance=1.0, MatchmakingService="Epic")
+LinkTypeMatchmakingServicePercentChance=(LinkType="Creative:Island", PercentChance=1.0, MatchmakingService="Epic")
!PublicUGCLinkTypeMatchmakingServicePercentChance=ClearArray
+PublicUGCLinkTypeMatchmakingServicePercentChance=(LinkType="valkyrie:application", PercentChance=1.0, MatchmakingService="Epic")
+PublicUGCLinkTypeMatchmakingServicePercentChance=(LinkType="Creative:Island", PercentChance=1.0, MatchmakingService="Epic")

[/Script/FortniteGame.FortPawn]
EmoteToFireCooldownTime=0
bAllowUnlockedItems=true
"""

DefaultEngine = r"""[Core.Log]
LogEngine=All
LogNetDormancy=All
LogNetPartialBunch=All
OodleHandlerComponentLog=All
LogSpectatorBeacon=All
LogHttp=All
LogProfileSys=All
LogOnlineAccount=All
LogOnline=All
LogOnlineInteractions=All
LogAnalytics=All
PacketHandlerLog=All
LogPartyBeacon=All
LogNet=All
LogBeacon=All
LogNetTraffic=All
LogEOSSDK=All
LogXmpp=All
LogParty=All
LogHotfixManager=All
LogMatchmakingServiceClient=All
LogScriptCore=All
LogSkinnedMeshComp=All
LogFortAbility=All
LogContentBeacon=All
LogEasyAntiCheatServer=All
LogEasyAntiCheatClient=All
LogBattlEye=All

[ConsoleVariables]
"""

DefaultRuntimeOptions = r""""""

@is_fortnite_agent
def account_request(self, flow: http.HTTPFlow):
    pass

@is_fortnite_agent
def account_response(self, flow: http.HTTPFlow):
    url = flow.request.pretty_url.lower()
    if url.endswith('game.ini') or '/game.ini' in url:
        flow.response = http.Response.make(200, DefaultGame, {"Content-Type": "text/plain"})
    elif url.endswith('engine.ini') or '/engine.ini' in url:
        flow.response = http.Response.make(200, DefaultEngine, {"Content-Type": "text/plain"})

@is_fortnite_agent
def storefront_response(self, flow: http.HTTPFlow):
    pass

user32 = ctypes.windll.user32
shell32 = ctypes.windll.shell32
kernel32 = ctypes.windll.kernel32
user32.DefWindowProcW.restype = ctypes.c_ssize_t
user32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, ctypes.c_size_t, ctypes.c_ssize_t]
user32.PostMessageW.restype = wt.BOOL
user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, ctypes.c_size_t, ctypes.c_ssize_t]
user32.LoadImageW.restype = wt.HANDLE
user32.LoadImageW.argtypes = [wt.HINSTANCE, wt.LPCWSTR, wt.UINT, ctypes.c_int, ctypes.c_int, wt.UINT]
WM_CLOSE = 0x0010
WM_DESTROY = 0x0002
WM_QUIT = 0x0012
WM_COMMAND = 0x0111
WM_NULL = 0x0000
WM_RBUTTONUP = 0x0205
WM_USER = 0x0400
WM_TRAYICON = WM_USER + 1
NIM_ADD = 0x00000000
NIM_DELETE = 0x00000002
NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004
IDI_APPLICATION = 32512
IMAGE_ICON = 1
LR_LOADFROMFILE = 0x00000010
LR_DEFAULTSIZE = 0x00000040
IDM_EXIT = 1001
MF_STRING = 0x00000000
TPM_RETURNCMD = 0x0100
TPM_RIGHTBUTTON = 0x0002
WPARAM = ctypes.c_size_t
LPARAM = ctypes.c_ssize_t
LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, WPARAM, LPARAM)

class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ('cbSize', wt.DWORD),
        ('hWnd', wt.HWND),
        ('uID', wt.UINT),
        ('uFlags', wt.UINT),
        ('uCallbackMessage', wt.UINT),
        ('hIcon', wt.HICON),
        ('szTip', wt.WCHAR * 128),
        ('dwState', wt.DWORD),
        ('dwStateMask', wt.DWORD),
        ('szInfo', wt.WCHAR * 256),
        ('uVersion', wt.UINT),
        ('szInfoTitle', wt.WCHAR * 64),
        ('dwInfoFlags', wt.DWORD),
        ('guidItem', ctypes.c_byte * 16),
        ('hBalloonIcon', wt.HICON),
    ]

class WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ('style', wt.UINT),
        ('lpfnWndProc', WNDPROC),
        ('cbClsExtra', ctypes.c_int),
        ('cbWndExtra', ctypes.c_int),
        ('hInstance', wt.HINSTANCE),
        ('hIcon', wt.HICON),
        ('hCursor', wt.HANDLE),
        ('hbrBackground', wt.HANDLE),
        ('lpszMenuName', wt.LPCWSTR),
        ('lpszClassName', wt.LPCWSTR),
    ]

_tray_state = {'hwnd': None, 'on_exit': None, 'atexit_registered': False, 'icon': None}

if win32api is None and os.name == 'nt':
    try:
        kernel32 = ctypes.windll.kernel32
        PHANDLER_ROUTINE = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_uint)
        def ctypes_set_console_ctrl_handler(handler):
            kernel32.SetConsoleCtrlHandler.argtypes = [PHANDLER_ROUTINE, ctypes.c_int]
            kernel32.SetConsoleCtrlHandler.restype = ctypes.c_int
            return kernel32.SetConsoleCtrlHandler(PHANDLER_ROUTINE(handler), 1)
    except Exception:
        ctypes_set_console_ctrl_handler = None
else:
    ctypes_set_console_ctrl_handler = None

def _load_icon(path):
    if path:
        handle = user32.LoadImageW(None, str(path), IMAGE_ICON, 0, 0, LR_LOADFROMFILE | LR_DEFAULTSIZE)
        if handle:
            _tray_state['icon'] = handle
            return handle
    return user32.LoadIconW(None, IDI_APPLICATION)

def _remove_icon(hwnd):
    nid = NOTIFYICONDATAW()
    nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
    nid.hWnd = hwnd
    shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))

def _show_menu(hwnd):
    menu = user32.CreatePopupMenu()
    user32.AppendMenuW(menu, MF_STRING, IDM_EXIT, 'Exit')
    point = wt.POINT()
    user32.GetCursorPos(ctypes.byref(point))
    user32.SetForegroundWindow(hwnd)
    cmd = user32.TrackPopupMenu(menu, TPM_RETURNCMD | TPM_RIGHTBUTTON, point.x, point.y, 0, hwnd, None)
    user32.DestroyMenu(menu)
    user32.PostMessageW(hwnd, WM_NULL, 0, 0)
    if cmd == IDM_EXIT:
        user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)

def _wnd_proc(hwnd, msg, wparam, lparam):
    if msg == WM_TRAYICON and lparam == WM_RBUTTONUP:
        _show_menu(hwnd)
        return 0
    if msg == WM_COMMAND and wparam == IDM_EXIT:
        user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
        return 0
    if msg == WM_CLOSE:
        user32.DestroyWindow(hwnd)
        return 0
    if msg == WM_DESTROY:
        _remove_icon(hwnd)
        _tray_state['hwnd'] = None
        user32.PostQuitMessage(0)
        return 0
    return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

def _tray_loop(tooltip, icon_path):
    hinstance = kernel32.GetModuleHandleW(None)
    class_name = 'SonicTrayWnd'
    icon = _load_icon(icon_path)
    wndproc = WNDPROC(_wnd_proc)
    wc = WNDCLASSW()
    wc.lpfnWndProc = wndproc
    wc.hInstance = hinstance
    wc.hIcon = icon
    wc.lpszClassName = class_name
    user32.RegisterClassW(ctypes.byref(wc))
    hwnd = user32.CreateWindowExW(0, class_name, tooltip, 0, 0, 0, 0, None, None, hinstance, None)
    if not hwnd:
        return
    _tray_state['hwnd'] = hwnd
    nid = NOTIFYICONDATAW()
    nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
    nid.hWnd = hwnd
    nid.uID = 1
    nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
    nid.uCallbackMessage = WM_TRAYICON
    nid.hIcon = icon
    nid.szTip = tooltip
    shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))
    msg = wt.MSG()
    while True:
        result = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
        if result <= 0:
            break
        user32.TranslateMessage(ctypes.byref(msg))
        user32.DispatchMessageW(ctypes.byref(msg))
    _remove_icon(hwnd)
    _tray_state['hwnd'] = None
    on_exit = _tray_state.get('on_exit')
    if callable(on_exit):
        try:
            on_exit()
        except Exception:
            pass

def stop():
    hwnd = _tray_state.get('hwnd')
    if hwnd:
        try:
            user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
        except Exception:
            pass

def start(tooltip="Sonic", on_exit=None, icon_path=None):
    if os.name != 'nt':
        return None
    _tray_state['on_exit'] = on_exit
    if not _tray_state['atexit_registered']:
        atexit.register(stop)
        _tray_state['atexit_registered'] = True
    thread = Thread(target=_tray_loop, args=(tooltip, icon_path), daemon=True, name='tray-icon')
    thread.start()
    return thread

@is_fortnite_agent
def versioncheck_response(self, flow: http.HTTPFlow):
    url = flow.request.pretty_url
    method = flow.request.method
    if method != "GET":
        return
    if "versioncheck" not in url:
        return
    flow.response = http.Response.make(200, '{"type":"NO_UPDATE","version":"++Fortnite+Release-43.10-CL-60118918","allowedVersions":["*"],"message":"You are up to date.","app":"Fortnite"}', {"Content-Type": "application/json"})

DEFAULT_FAVORITES = ["AthenaDance:EID_SaltyBrim_Intro"]
DEFAULT_ARCHIVED = []

_NON_COSMETIC_PREFIXES = {'AccountResource', 'AthenaSeason', 'ChallengeBundle', 'ChallengeBundleCompletionToken', 'ChallengeBundleSchedule', 'ConditionalAction', 'Loadout', 'Quest', 'RepeatableDailiesCard', 'Token'}
_EXCLUDED_TEMPLATE_IDS = {'AthenaPickaxe:defaultpickaxe', 'AthenaCharacter:cid_defaultoutfit'}

def _is_cosmetic_item(item):
    if not isinstance(item, dict):
        return False
    template_id = item.get('templateId') or item.get('id')
    if not isinstance(template_id, str):
        return False
    template_id = str(template_id)
    if ':' not in template_id:
        return False
    template_id_lower = template_id.lower()
    excluded_lower = {tid.lower() for tid in _EXCLUDED_TEMPLATE_IDS}
    if template_id_lower in excluded_lower:
        return False
    prefix = template_id.split(':', 1)[0].lower()
    non_cosmetic_lower = {p.lower() for p in _NON_COSMETIC_PREFIXES}
    return prefix not in non_cosmetic_lower

def _cosmetic_items(items):
    if not isinstance(items, dict):
        return {}
    result = {}
    for item_id, item in items.items():
        if not isinstance(item, dict):
            continue
        if _is_cosmetic_item(item):
            result[item_id] = item
    return result

def _extract_locker_ids(url):
    try:
        parts = [part for part in urlsplit(url).path.split('/') if part]
        locker_index = parts.index('locker')
        if len(parts) > locker_index + 4 and parts[locker_index + 1] == 'v4':
            deployment_id = parts[locker_index + 2]
            if parts[locker_index + 3] in ('account', 'accounts') and parts[locker_index + 4]:
                return deployment_id, parts[locker_index + 4], parts[locker_index + 5:]
    except (ValueError, IndexError):
        pass
    return None, None, []

def _locker_variants(attributes):
    owned = {}
    active = {}
    variants = attributes.get('variants') if isinstance(attributes, dict) else None
    if not isinstance(variants, list):
        return owned, active
    for variant in variants:
        if not isinstance(variant, dict):
            continue
        channel = variant.get('channel')
        if not channel:
            continue
        active_tag = variant.get('active')
        owned_tags = variant.get('owned')
        if isinstance(owned_tags, list):
            owned[str(channel)] = [{'variantTag': str(tag)} for tag in owned_tags if tag]
        if active_tag:
            active[str(channel)] = {'variantTag': str(active_tag)}
    return owned, active

def _locker_source_items(self):
    live = _cosmetic_items(getattr(self, 'athena', {}) or {})
    return _ensure_favorite_items(live)

def _cosmetic_data_item(item_id, item):
    attributes = item.get('attributes') if isinstance(item, dict) else {}
    if not isinstance(attributes, dict):
        attributes = {}
    template_id = str(item.get('templateId') or '')
    owned, active = _locker_variants(attributes)
    creation_time = attributes.get('creation_time') or attributes.get('creationTime') or _current_time()
    updated_time = attributes.get('updated_time') or attributes.get('updatedTime') or creation_time
    result = {
        'athenaItemId': str(item_id),
        'templateId': template_id,
        'cosmeticItemId': template_id,
        'creationTime': creation_time,
        'updatedTime': updated_time,
        'activeVariants': active,
    }
    if owned:
        result['ownedVariants'] = owned
    return result

def _locker_page(flow, items):
    entries = sorted(items.items(), key=lambda entry: (str(entry[1].get('templateId') or ''), str(entry[0])))
    query = parse_qs(urlsplit(flow.request.pretty_url).query)
    offset_token = (query.get('nextToken') or query.get('start') or ['0'])[0]
    try:
        offset = max(0, int(offset_token))
    except (TypeError, ValueError):
        offset = 0
    limit_value = (query.get('limit') or [None])[0]
    try:
        limit = int(limit_value) if limit_value is not None else len(entries)
    except (TypeError, ValueError):
        limit = len(entries)
    if limit <= 0:
        limit = len(entries) or 1
    page = entries[offset:offset + limit]
    next_offset = offset + limit
    has_more = next_offset < len(entries)
    return page, (str(next_offset) if has_more else None)

def _handle_locker_items_get(self, flow, deployment_id, account_id):
    source = _locker_source_items(self)
    page, next_token = _locker_page(flow, source)
    cosmetic_items = [_cosmetic_data_item(item_id, item) for item_id, item in page if isinstance(item, dict) and item.get('templateId')]
    response = {
        'requestTime': _current_time(),
        'cosmeticItems': cosmetic_items,
    }
    if next_token is not None:
        response['nextToken'] = next_token
    flow.response = http.Response.make(200, json.dumps(response), {'Content-Type': 'application/json'})

def _handle_cosmetic_data(self, flow, account_id):
    source = _locker_source_items(self)
    page, next_token = _locker_page(flow, source)
    cosmetic_items = [_cosmetic_data_item(item_id, item) for item_id, item in page if isinstance(item, dict) and item.get('templateId')]
    response = {'requestTime': _current_time(), 'cosmeticItems': cosmetic_items}
    if next_token is not None:
        response['nextToken'] = next_token
    flow.response = http.Response.make(200, json.dumps(response), {'Content-Type': 'application/json'})

def _handle_locker_request(self, flow):
    deployment_id, account_id, parts = _extract_locker_ids(flow.request.pretty_url)
    if not account_id or not parts:
        return False
    endpoint = parts[0]
    method = flow.request.method.upper()
    if method == 'GET' and endpoint == 'items':
        _handle_locker_items_get(self, flow, deployment_id, account_id)
        return True
    if method == 'GET' and endpoint == 'cosmetic-data':
        _handle_cosmetic_data(self, flow, account_id)
        return True
    if method == 'POST' and endpoint == 'lock-in-immutable-item':
        flow.response = http.Response.make(204, b'', {})
        return True
    if method == 'PATCH' and endpoint == 'companion-name':
        flow.response = http.Response.make(204, b'', {})
        return True
    return False

def _current_time():
    return datetime.now(timezone.utc).isoformat() + 'Z'

def _favorite_item_key(template_id):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f'sonic-favorite:{template_id}'))

def _favorite_item(template_id):
    return {
        'templateId': template_id,
        'attributes': {
            'max_level_bonus': 0,
            'archived': False,
            'level': 1,
            'item_seen': True,
            'xp': 0,
            'variants': [],
            'favorite': True,
            'creationTime': _current_time(),
            'rarity': 'EFortRarity::Uncommon',
            'display_name': template_id,
            'gameplay_tags': [],
            'meta': {},
            'dynamic_rarity': False,
        },
        'quantity': 1,
    }

def _ensure_favorite_items(items):
    if not isinstance(items, dict):
        items = {}
    for favorite_id in DEFAULT_FAVORITES:
        if not favorite_id or not _is_cosmetic_item({'templateId': favorite_id}):
            continue
        favorite_id_lower = str(favorite_id).lower()
        item_key = None
        item = None
        for candidate_key, candidate in items.items():
            if isinstance(candidate, dict):
                candidate_tid = str(candidate.get('templateId') or candidate.get('id') or '').lower()
                if candidate_tid == favorite_id_lower:
                    item_key = candidate_key
                    item = candidate
                    break
        if item is None:
            candidate = items.get(favorite_id)
            if isinstance(candidate, dict):
                candidate_tid = str(candidate.get('templateId') or candidate.get('id') or '').lower()
                if candidate_tid in (None, '', favorite_id_lower):
                    item_key = favorite_id
                    item = candidate
        if item is None:
            item_key = _favorite_item_key(favorite_id)
            if item_key in items and isinstance(items.get(item_key), dict):
                existing_tid = str(items[item_key].get('templateId') or items[item_key].get('id') or '').lower()
                if existing_tid != favorite_id_lower:
                    item_key = str(uuid.uuid4())
            items[item_key] = _favorite_item(favorite_id)
            item = items[item_key]
        if 'templateId' not in item or not item['templateId']:
            item['templateId'] = favorite_id
        item['quantity'] = item.get('quantity', 1)
        attributes = item.get('attributes')
        if not isinstance(attributes, dict):
            attributes = {}
            item['attributes'] = attributes
        attributes['favorite'] = True
        attributes.setdefault('archived', False)
        attributes.setdefault('item_seen', True)
    return items

def _iter_profiles(data):
    if not isinstance(data, dict):
        return
    profile_changes = data.get('profileChanges', [])
    if isinstance(profile_changes, list):
        for change in profile_changes:
            if not isinstance(change, dict):
                continue
            profile = change.get('profile')
            if isinstance(profile, dict):
                yield profile
    profile = data.get('profile')
    if isinstance(profile, dict):
        yield profile

def _extract_profile_ids(url):
    parts = [part for part in url.split('/') if part]
    try:
        profile_index = parts.index('profile')
        tail = parts[profile_index + 1:]
        for part in tail:
            if len(part) == 32 and all(ch in '0123456789abcdefABCDEF' for ch in part):
                return None, part
        if len(tail) >= 2 and tail[1] in ('client', 'Client'):
            return None, tail[0]
        if len(tail) >= 2:
            return tail[0], tail[1]
    except (ValueError, IndexError):
        pass
    return None, None

def _inject_uploaded_into_response(self, flow):
    try:
        data = json.loads(flow.response.get_text())
    except Exception:
        return
    deployment_id, account_id = _extract_profile_ids(flow.request.pretty_url)
    injected_items = None
    for profile in _iter_profiles(data):
        items = profile.get('items')
        if not isinstance(items, dict):
            items = {}
            profile['items'] = items
        profile_account_id = profile.get('accountId')
        if profile_account_id:
            self.athena_account_id = str(profile_account_id)
        elif account_id:
            self.athena_account_id = account_id
        _ensure_favorite_items(items)
        injected_items = items
        if 'stats' in profile:
            self.athena_stats = profile.get('stats')
    if injected_items is not None:
        self.athena = injected_items
        flow.response.text = json.dumps(data)

@is_fortnite_agent
def mcp_response(self, flow: http.HTTPFlow):
    url = flow.request.pretty_url
    method = flow.request.method
    if not hasattr(self, 'profileRevision'):
        self.profileRevision = 1
    if not hasattr(self, 'athena'):
        self.athena = {}
    if not hasattr(self, 'athena_stats'):
        self.athena_stats = None
    if not hasattr(self, 'athena_account_id'):
        self.athena_account_id = ''
    if not hasattr(self, 'athena_deployment_id'):
        self.athena_deployment_id = ''
    if _handle_locker_request(self, flow):
        return
    if 'profileId=athena' not in url or method != 'POST':
        return
    deployment_id, account_id = _extract_profile_ids(url)
    if deployment_id:
        self.athena_deployment_id = deployment_id
    if account_id:
        self.athena_account_id = account_id
    if '/ClientQuestLogin' in url or '/QueryProfile' in url:
        _inject_uploaded_into_response(self, flow)
        return

shutdown_event = None
_mitmproxy_task = None
_mitm_master = None
_shutdown_executed = False
main_loop = None
_shutdown_started = False
_fortnite_detected = False

if getattr(sys, 'frozen', False):
    INTERNAL_ASSETS_DIR = Path(sys._MEIPASS)
    try:
        os.chdir(app_dir())
    except OSError:
        pass
else:
    INTERNAL_ASSETS_DIR = Path(__file__).parent

import warnings
from cryptography.utils import CryptographyDeprecationWarning
warnings.filterwarnings('ignore', category=CryptographyDeprecationWarning)

def set_proxy_settings(proxy_server: str, enable_proxy: int):
    reg_path = 'Software\\Microsoft\\Windows\\CurrentVersion\\Internet Settings'
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, reg_path, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, 'ProxyServer', 0, winreg.REG_SZ, proxy_server)
            winreg.SetValueEx(key, 'ProxyEnable', 0, winreg.REG_DWORD, enable_proxy)
        user32 = ctypes.windll.user32
        user32.SendMessageTimeoutW(65535, 26, 0, 'Environment', 0, 5000, None)
        wininet = ctypes.windll.wininet
        wininet.InternetSetOptionW(0, 39, None, 0)
        wininet.InternetSetOptionW(0, 37, None, 0)
    except Exception:
        pass

def kill_process_by_name(name: str):
    try:
        for proc in psutil.process_iter(['pid', 'name']):
            if proc.info['name'].lower() == name.lower():
                try:
                    proc.kill()
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    pass
    except Exception:
        pass

def kill_processes_on_port(port: int):
    try:
        for proc in psutil.process_iter(['pid', 'name', 'connections']):
            if proc.info.get('pid') == os.getpid():
                continue
            if proc.info['connections']:
                for conn in proc.info['connections']:
                    if conn.laddr and conn.laddr.port == port:
                        try:
                            proc.kill()
                        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                            pass
    except Exception:
        pass

def on_exit():
    set_proxy_settings('', 0)
    processes_to_kill = ['FortniteClient-Win64-Shipping_EAC_EOS.exe', 'FortniteClient-Win64-Shipping.exe', 'FortniteLauncher.exe']
    for process_name in processes_to_kill:
        kill_process_by_name(process_name)

def _run_quiet(cmd: list):
    try:
        if os.name == 'nt':
            subprocess.run(cmd, check=False, capture_output=True, text=True, creationflags=subprocess.CREATE_NO_WINDOW)
        else:
            subprocess.run(cmd, check=False, capture_output=True, text=True)
    except Exception:
        pass

def force_stop_everything_windows():
    global _shutdown_executed
    if _shutdown_executed:
        return
    _shutdown_executed = True
    processes_to_kill = ['mitmproxy.exe', 'mitmdump.exe', 'FortniteClient-Win64-Shipping.exe', 'FortniteClient-Win64-Shipping_EAC_EOS.exe', 'FortniteClient-Win64-Shipping_EAC.exe', 'EasyAntiCheat.exe', 'EasyAntiCheat_EOS.exe', 'BEService.exe', 'BEClient_x64.exe', 'EOSBootStrapper.exe', 'EOSOverlayRenderer-Win64-Shipping.exe', 'EpicOnlineServicesUserHelper.exe', 'EpicOnlineServicesHost.exe', 'EpicGamesLauncher.exe', "Sonic.exe"]
    for process in processes_to_kill:
        _run_quiet(['taskkill', '/f', '/im', process])
    try:
        set_proxy_settings('', 0)
    except Exception:
        pass
    for reg_path in ['Software\\Microsoft\\Windows\\CurrentVersion\\Internet Settings', 'Software\\Microsoft\\Windows\\CurrentVersion\\Internet Settings\\Connections', 'Software\\Microsoft\\Windows\\CurrentVersion\\Internet Settings\\LAN Proxy']:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, reg_path, 0, winreg.KEY_SET_VALUE) as key:
                for value_name in ['ProxyServer', 'ProxyEnable', 'ProxyOverride', 'AutoConfigURL', 'ProxySettings']:
                    try:
                        winreg.DeleteValue(key, value_name)
                    except FileNotFoundError:
                        pass
        except (OSError, FileNotFoundError):
            continue
    try:
        reg_path = 'Software\\Microsoft\\Windows\\CurrentVersion\\Internet Settings'
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, reg_path, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, 'ProxyEnable', 0, winreg.REG_DWORD, 0)
    except (OSError, FileNotFoundError):
        pass
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, 'Software\\Microsoft\\Windows\\CurrentVersion\\Internet Settings\\Connections', 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, 'DefaultConnectionSettings', 0, winreg.REG_BINARY, b'\x00')
    except (OSError, FileNotFoundError):
        pass
    _run_quiet(['ipconfig', '/flushdns'])

def _sigint_handler(_signum, _frame):
    global _shutdown_started
    if _shutdown_started:
        return
    _shutdown_started = True
    try:
        shutdown_event.set()
    except Exception:
        pass
    try:
        if main_loop is not None:
            def _cancel_tasks_and_shutdown_master():
                try:
                    if _mitmproxy_task is not None:
                        _mitmproxy_task.cancel()
                except Exception:
                    pass
                master = _mitm_master
                if master is not None:
                    shutdown_fn = getattr(master, 'shutdown', None)
                    if callable(shutdown_fn):
                        shutdown_fn()
            main_loop.call_soon_threadsafe(_cancel_tasks_and_shutdown_master)
    except Exception:
        pass
    if os.name == 'nt':
        force_stop_everything_windows()
    return True

class Proxy:
    def __init__(self):
        self.last_fortnite_request_time = 0
        self.fortnite_detected_count = 0
    async def request(self, flow: http.HTTPFlow) -> None:
        url = flow.request.pretty_url
        method = flow.request.method
        if any(domain in url for domain in ['epicgames.com', 'fortnite.com', 'eonfn.dev']) and method in ['GET', 'POST', 'PUT', 'PATCH']:
            self.last_fortnite_request_time = time.time()
            self.fortnite_detected_count += 1
        try:
            account_request(self, flow)
        except Exception:
            pass
    def response(self, flow: http.HTTPFlow):
        url = flow.request.pretty_url
        try:
            account_response(self, flow)
            mcp_response(self, flow)
            storefront_response(self, flow)
            versioncheck_response(self, flow)
        except Exception:
            pass

def is_certificate_installed() -> bool:
    try:
        ca_cert = CertStore.from_store(path=os.path.expanduser('~/.mitmproxy/'), basename='mitmproxy', key_size=2048).default_ca
        if not ca_cert:
            return False
        mitm_fingerprint = ca_cert.fingerprint()
        for cert_der, _, _ in ssl.enum_certificates('ROOT'):
            cert_obj = x509.load_der_x509_certificate(cert_der)
            if cert_obj.fingerprint(hashes.SHA256()) == mitm_fingerprint:
                return True
        return False
    except Exception:
        return False

async def install_certificate():
    cert_path = os.path.expanduser('~/.mitmproxy/mitmproxy-ca-cert.cer')
    max_attempts = 5
    attempts = 0
    if not is_certificate_installed():
        while attempts < max_attempts:
            try:
                subprocess.run(['certutil.exe', '-user', '-addstore', 'Root', cert_path], check=True, capture_output=True)
                break
            except subprocess.CalledProcessError:
                attempts += 1
                await asyncio.sleep(1)
            except FileNotFoundError:
                return
            except Exception:
                attempts += 1
                await asyncio.sleep(1)

async def is_fortnite_running() -> bool:
    fortnite_processes = ['FortniteClient-Win64-Shipping_EAC_EOS.exe', 'FortniteClient-Win64-Shipping_EAC.exe', 'FortniteClient-Win64-Shipping.exe', 'FortniteLauncher.exe']
    try:
        for proc in psutil.process_iter(['name']):
            if proc.info['name'] in fortnite_processes:
                return True
        return False
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return False

async def run_mitmproxy(proxy: Proxy):
    global _mitm_master
    logging.getLogger('mitmproxy').setLevel(logging.CRITICAL)
    logging.getLogger('mitmproxy.websocket').setLevel(logging.CRITICAL)
    logging.getLogger('websockets').setLevel(logging.CRITICAL)
    logging.getLogger('mitmproxy.proxy').setLevel(logging.CRITICAL)
    logging.getLogger('mitmproxy.server').setLevel(logging.CRITICAL)
    try:
        opts = options.Options(listen_host='127.0.0.1', listen_port=1942)
        master = DumpMaster(opts, with_termlog=False, with_dumper=False)
        _mitm_master = master
        master.addons.add(proxy)
        set_proxy_settings('127.0.0.1:1942', 1)
        await master.run()
        return master
    except asyncio.CancelledError:
        raise
    except Exception:
        raise

async def run_proxy():
    global _mitmproxy_task, _mitm_master, main_loop, shutdown_event
    shutdown_event = asyncio.Event()
    main_loop = asyncio.get_running_loop()
    proxy = Proxy()
    fortnite_detected = False
    fortnite_stopped_at = None
    mitmproxy_task = None
    try:
        await install_certificate()

        while not shutdown_event.is_set():
            is_running = await is_fortnite_running()
            if is_running and not fortnite_detected:
                fortnite_detected = True
                fortnite_stopped_at = None
                kill_processes_on_port(1942)
                try:
                    mitmproxy_task = asyncio.create_task(run_mitmproxy(proxy))
                    _mitmproxy_task = mitmproxy_task
                except Exception:
                    pass
            elif not is_running and fortnite_detected:
                fortnite_detected = False
                fortnite_stopped_at = time.time()
                set_proxy_settings('', 0)
                if mitmproxy_task:
                    mitmproxy_task.cancel()
                    mitmproxy_task = None
                    _mitmproxy_task = None
                try:
                    master = _mitm_master
                    if master is not None:
                        shutdown_fn = getattr(master, 'shutdown', None)
                        if callable(shutdown_fn):
                            shutdown_fn()
                except Exception:
                    pass
            elif not is_running and fortnite_stopped_at is not None and time.time() - fortnite_stopped_at >= 60:
                shutdown_event.set()
            await asyncio.sleep(2)
    except asyncio.CancelledError:
        pass
    finally:
        shutdown_event.set()
        if mitmproxy_task:
            mitmproxy_task.cancel()
        try:
            master = _mitm_master
            if master is not None:
                shutdown_fn = getattr(master, 'shutdown', None)
                if callable(shutdown_fn):
                    shutdown_fn()
        except Exception:
            pass
        if os.name == 'nt':
            force_stop_everything_windows()
        else:
            on_exit()

def start_async_loop():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(run_proxy())

def check_and_close_fortnite():
    fortnite_processes = ['FortniteClient-Win64-Shipping_EAC_EOS.exe', 'FortniteClient-Win64-Shipping_EAC.exe', 'FortniteClient-Win64-Shipping.exe', 'FortniteLauncher.exe']
    found = False
    try:
        for proc in psutil.process_iter(['name']):
            if proc.info['name'] in fortnite_processes:
                found = True
                try:
                    proc.kill()
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    pass
    except Exception:
        pass
    return found

if __name__ == '__main__':
    check_and_close_fortnite()
    try:
        if hasattr(signal, 'SIGINT'):
            signal.signal(signal.SIGINT, _sigint_handler)
        if hasattr(signal, 'SIGTERM'):
            signal.signal(signal.SIGTERM, _sigint_handler)

        if win32api is not None and hasattr(win32api, 'SetConsoleCtrlHandler'):
            win32api.SetConsoleCtrlHandler(lambda s: (_sigint_handler(s, None), True)[1], True)
        elif ctypes_set_console_ctrl_handler is not None:
            ctypes_set_console_ctrl_handler(lambda s: (_sigint_handler(s, None), True)[1])
    except Exception:
        pass
    if os.name == 'nt':
        try:
            tray_icon_path = INTERNAL_ASSETS_DIR / 'Images' / 'icon.ico'
            if getattr(sys, 'frozen', False) and not tray_icon_path.is_file():
                tray_icon_path = Path(sys.executable).resolve().parent / 'Images' / 'icon.ico'
            start(
                tooltip="Sonic",
                icon_path=tray_icon_path if tray_icon_path.is_file() else None,
                on_exit=lambda: (force_stop_everything_windows(), os._exit(0))
            )
        except Exception:
            pass
    proxy_thread = Thread(target=start_async_loop, daemon=True)
    proxy_thread.start()
    try:
        proxy_thread.join()
    except KeyboardInterrupt:
        _sigint_handler(None, None)
