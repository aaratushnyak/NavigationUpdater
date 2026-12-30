"""Display Audio (non-navigation) client and downloader via update.*.com latInfo, legacy notice popups, and Mobis CDN."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
import re
import time
import zipfile

import httpx

from backend.downloader import DownloadCancelledError
from backend.hmg_client import BRAND_CODES, HmgClient

PORTAL_HOSTS: dict[str, str] = {
    "hyundai": "https://update.hyundai.com",
    "kia": "https://update.kia.com",
    "genesis": "https://update.genesis.com",
}

WEB_USER_AGENT = "Mozilla/5.0"
_CACHE_TTL_SECONDS = 600.0
_models_cache: dict[tuple[str, str], tuple[float, list[DisplayAudioModel]]] = {}

# Language code used by legacy `/{REGION}/{LANG}/updateNoticeList` portals.
LEGACY_NOTICE_LANGS: dict[str, str] = {
    "AU": "EN",
    "NZ": "EN",
    "ME": "EN",
    "IN": "E1",
    "BR": "EN",
    "MX": "ES",
    "ID": "E1",
    "SG": "E1",
    "JP": "JA",
    "RU": "RU",
    "TR": "TR",
}

VIN_SUPPORTED_REGIONS: frozenset[str] = frozenset({"US", "CA", "EU", "KR", "AU"})

_NOTICE_LINK_RE = re.compile(
    r'<a[^>]+href=["\']([^"\']*updateNoticeView/([^"\'/?#]+))["\'][^>]*>(.*?)</a>',
    re.S | re.I,
)
_DISPLAY_AUDIO_TITLE_RE = re.compile(
    r"display\s*audio|дисплей\s*аудио|디스플레이\s*오디오|ディスプレイ\s*オーディオ|ekranlı\s*ses|áudio\s*display",
    re.I,
)


@dataclass(frozen=True)
class DisplayAudioResource:
    """Curated official service portal or community resource for Display Audio (D2V)."""

    title: str
    url: str
    category: str  # "official" | "community"
    badge: str
    description: str
    brands: tuple[str, ...] = ("hyundai", "kia", "genesis")
    regions: tuple[str, ...] = ()  # Empty means global / shown across regions

    def to_dict(self) -> dict[str, str]:
        return {
            "title": self.title,
            "url": self.url,
            "category": self.category,
            "badge": self.badge,
            "description": self.description,
        }


# Verified official portal entry paths per (brand, region) for direct linking.
OFFICIAL_PORTAL_PATHS: dict[tuple[str, str], str] = {
    ("hyundai", "EU"): "/EU/EN/home",
    ("kia", "EU"): "/EU/EN/home",
    ("genesis", "EU"): "/EU/EN/home",
    ("hyundai", "US"): "/US/EN/home",
    ("kia", "US"): "/US/EN/home",
    ("genesis", "US"): "/US/EN/home",
    ("hyundai", "CA"): "/CA/EN/home",
    ("kia", "CA"): "/CA/EN/home",
    ("genesis", "CA"): "/CA/EN/home",
    ("hyundai", "KR"): "/KR/KO/home",
    ("kia", "KR"): "/KR/KO/home",
    ("genesis", "KR"): "/KR/KO/home",
    ("hyundai", "AU"): "/AU/EN/Main",
    ("kia", "AU"): "/AU/EN/Main",
    ("genesis", "AU"): "/AU/EN/Main",
    ("hyundai", "NZ"): "/NZ/EN/Main",
    ("kia", "NZ"): "/NZ/EN/Main",
    ("genesis", "NZ"): "/NZ/EN/Main",
    ("hyundai", "ME"): "/ME/EN/Main",
    ("kia", "ME"): "/ME/EN/Main",
    ("genesis", "ME"): "/ME/EN/Main",
    ("hyundai", "BR"): "/BR/PT/Main",
    ("hyundai", "MX"): "/MX/ES/Main",
    ("kia", "MX"): "/MX/ES/home",
    ("hyundai", "IN"): "/IN/E1/Main",
    ("kia", "IN"): "/IN/E1/Main",
    ("hyundai", "ID"): "/ID/ID/Main",
    ("kia", "ID"): "/ID/ID/home",
    ("hyundai", "SG"): "/SG/E1/Main",
    ("kia", "SG"): "/SG/EN/home",
    ("hyundai", "JP"): "/JP/JA/Main",
    ("hyundai", "RU"): "/RU/RU/Main",
    ("kia", "RU"): "/RU/RU/Main",
    ("genesis", "RU"): "/RU/RU/Main",
    ("hyundai", "TR"): "/TR/TR/Main",
    ("kia", "TR"): "/TR/TR/Main",
}

REGIONAL_DISPLAY_AUDIO_RESOURCES: tuple[DisplayAudioResource, ...] = (
    # --- Official Factory Service / TSB Portals (by region) ---
    DisplayAudioResource(
        title="Hyundai Europe GSW (Global Service Way)",
        url="https://service.hyundai-motor.com",
        category="official",
        badge="Official EU • TSB",
        description="Official Hyundai Europe dealer & independent-repairer portal with TSBs and EUR.D2V Display Audio updates by VIN (short-term paid EU access).",
        brands=("hyundai",),
        regions=("EU", "TR"),
    ),
    DisplayAudioResource(
        title="Kia Europe Hotline (KGIS)",
        url="https://www.kia-hotline.com",
        category="official",
        badge="Official EU • TSB",
        description="Official Kia dealer & independent-repairer portal with TSBs and EUR.D2V / DA 2.0V firmware bulletins by VIN (short-term paid access).",
        brands=("kia",),
        regions=("EU", "TR", "NZ", "ME", "BR", "IN", "ID", "SG", "RU"),
    ),
    DisplayAudioResource(
        title="Genesis Europe Service",
        url="https://service.genesis.com",
        category="official",
        badge="Official EU • TSB",
        description="Official Genesis Europe service portal for TSBs and factory workshop software bulletins.",
        brands=("genesis",),
        regions=("EU",),
    ),
    DisplayAudioResource(
        title="Hyundai Global Service Way (GSW)",
        url="https://gsw.hyundai-motor.com",
        category="official",
        badge="Official Global • TSB",
        description="Official Hyundai global dealer & workshop portal (GSW / GDS) for regional TSBs and factory Display Audio firmware packages.",
        brands=("hyundai", "genesis"),
        regions=("NZ", "ME", "BR", "MX", "IN", "ID", "SG", "JP", "RU", "AU", "KR"),
    ),
    DisplayAudioResource(
        title="Hyundai TechInfo (North America)",
        url="https://www.hyundaitechinfo.com",
        category="official",
        badge="Official NA • TSB",
        description="Official Hyundai North America service & TSB portal (US/CA/MX) with Display Audio Gen1/Gen2V bulletins.",
        brands=("hyundai",),
        regions=("US", "CA", "MX"),
    ),
    DisplayAudioResource(
        title="Kia TechInfo (North America)",
        url="https://www.kiatechinfo.com",
        category="official",
        badge="Official NA • TSB",
        description="Official Kia North America service & TSB portal (US/CA/MX) with Display Audio Gen2V bulletins.",
        brands=("kia",),
        regions=("US", "CA", "MX"),
    ),
    DisplayAudioResource(
        title="Genesis TechInfo (North America)",
        url="https://www.genesistechinfo.com",
        category="official",
        badge="Official NA • TSB",
        description="Official Genesis North America workshop manuals and software update TSBs.",
        brands=("genesis",),
        regions=("US", "CA"),
    ),
    # Regional official manufacturer support portals
    DisplayAudioResource(
        title="Hyundai New Zealand",
        url="https://www.hyundai.co.nz",
        category="official",
        badge="Official NZ",
        description="Official Hyundai NZ owner support, recall checks, and authorized dealer service locator for D2V updates.",
        brands=("hyundai",),
        regions=("NZ",),
    ),
    DisplayAudioResource(
        title="Kia New Zealand",
        url="https://www.kia.co.nz",
        category="official",
        badge="Official NZ",
        description="Official Kia NZ owner support and dealer network for non-navigation Display Audio servicing.",
        brands=("kia",),
        regions=("NZ",),
    ),
    DisplayAudioResource(
        title="Hyundai UAE",
        url="https://www.hyundai-uae.com",
        category="official",
        badge="Official ME • UAE",
        description="Official Hyundai UAE distributor support and service booking for Middle East infotainment/audio updates.",
        brands=("hyundai",),
        regions=("ME",),
    ),
    DisplayAudioResource(
        title="Hyundai Saudi Arabia",
        url="https://www.hyundaiksa.com",
        category="official",
        badge="Official ME • KSA",
        description="Official Hyundai KSA customer support and dealer service network for Middle East models.",
        brands=("hyundai",),
        regions=("ME",),
    ),
    DisplayAudioResource(
        title="Kia UAE",
        url="https://www.kia-uae.com",
        category="official",
        badge="Official ME • UAE",
        description="Official Kia UAE distributor support and service centers for Middle East infotainment updates.",
        brands=("kia",),
        regions=("ME",),
    ),
    DisplayAudioResource(
        title="Hyundai Brasil",
        url="https://www.hyundai.com.br",
        category="official",
        badge="Official BR",
        description="Official Hyundai Brazil portal for BlueMedia / Bluelink support, HB20 & Creta multimedia service bulletins.",
        brands=("hyundai",),
        regions=("BR",),
    ),
    DisplayAudioResource(
        title="Kia Brasil",
        url="https://www.kia.com.br",
        category="official",
        badge="Official BR",
        description="Official Kia Brazil owner support and authorized dealer network.",
        brands=("kia",),
        regions=("BR",),
    ),
    DisplayAudioResource(
        title="Hyundai México",
        url="https://www.hyundai.com.mx",
        category="official",
        badge="Official MX",
        description="Official Hyundai Mexico customer support and authorized dealer network for Display Audio updates.",
        brands=("hyundai",),
        regions=("MX",),
    ),
    DisplayAudioResource(
        title="Kia México",
        url="https://www.kia.com/mx",
        category="official",
        badge="Official MX",
        description="Official Kia Mexico owner portal and dealer service support.",
        brands=("kia",),
        regions=("MX",),
    ),
    DisplayAudioResource(
        title="Hyundai India",
        url="https://www.hyundai.co.in",
        category="official",
        badge="Official IN",
        description="Official Hyundai Motor India portal for Bluelink, MapCare, and Creta/Venue/i20 head unit service support.",
        brands=("hyundai",),
        regions=("IN",),
    ),
    DisplayAudioResource(
        title="Kia India",
        url="https://www.kia.com/in",
        category="official",
        badge="Official IN",
        description="Official Kia India portal for Kia Connect and Seltos/Sonet/Carens infotainment updates.",
        brands=("kia",),
        regions=("IN",),
    ),
    DisplayAudioResource(
        title="Hyundai Indonesia",
        url="https://www.hyundai.com/id",
        category="official",
        badge="Official ID",
        description="Official Hyundai Motors Indonesia portal for Bluelink and Creta/Stargazer/IONIQ dealer service support.",
        brands=("hyundai",),
        regions=("ID",),
    ),
    DisplayAudioResource(
        title="Kia Indonesia",
        url="https://www.kia.com/id",
        category="official",
        badge="Official ID",
        description="Official Kia Indonesia customer portal and authorized service centers.",
        brands=("kia",),
        regions=("ID",),
    ),
    DisplayAudioResource(
        title="Hyundai Singapore",
        url="https://www.hyundai.com.sg",
        category="official",
        badge="Official SG",
        description="Official Hyundai Singapore support and service center portal.",
        brands=("hyundai",),
        regions=("SG",),
    ),
    DisplayAudioResource(
        title="Kia Singapore",
        url="https://www.kia.com/sg",
        category="official",
        badge="Official SG",
        description="Official Kia Singapore (Cycle & Carriage) service and infotainment support.",
        brands=("kia",),
        regions=("SG",),
    ),
    DisplayAudioResource(
        title="Hyundai Mobility Japan",
        url="https://www.hyundai.com/jp",
        category="official",
        badge="Official JP",
        description="Official Hyundai Mobility Japan owner portal (also see /JP/JA/Main for Built-in Cam updates).",
        brands=("hyundai",),
        regions=("JP",),
    ),
    DisplayAudioResource(
        title="Hyundai Türkiye",
        url="https://www.hyundai.com/tr",
        category="official",
        badge="Official TR",
        description="Official Hyundai Assan Türkiye customer support and authorized service locator.",
        brands=("hyundai",),
        regions=("TR",),
    ),
    DisplayAudioResource(
        title="Kia Türkiye",
        url="https://www.kia.com.tr",
        category="official",
        badge="Official TR",
        description="Official Kia Türkiye customer support and authorized dealer network.",
        brands=("kia",),
        regions=("TR",),
    ),
    DisplayAudioResource(
        title="OEMDTC TSB Catalog",
        url="https://oemdtc.com",
        category="official",
        badge="TSB Index",
        description="Public archive of Display Audio Gen2V (D2V) Technical Service Bulletins, firmware build numbers, and CarPlay/Android Auto changelogs.",
        brands=("hyundai", "kia", "genesis"),
        regions=(),
    ),
    # --- Regional Community Forums & Technical Guides ---
    # Europe
    DisplayAudioResource(
        title="HyundaiBoard.de",
        url="https://www.hyundaiboard.de",
        category="community",
        badge="DE • Forum",
        description="Largest German Hyundai community with active EUR.D2V / Gen2V threads for i20, i30, Bayon, Kona, and Tucson.",
        brands=("hyundai", "genesis"),
        regions=("EU",),
    ),
    DisplayAudioResource(
        title="Kia-Motors.pl",
        url="https://forum.kia-motors.pl",
        category="community",
        badge="PL • Forum",
        description="Polish Kia community tracking EUR.D2V builds, FAT32 package layout, and updates for Ceed, XCeed, Stonic, Rio, Picanto, and Sportage.",
        brands=("kia",),
        regions=("EU",),
    ),
    DisplayAudioResource(
        title="CarWiki.de",
        url="https://carwiki.de",
        category="community",
        badge="DE • Guide",
        description="Step-by-step Display Audio Gen2V identification and USB update guides for European Hyundai and Kia models.",
        brands=("hyundai", "kia"),
        regions=("EU",),
    ),
    DisplayAudioResource(
        title="Kona-Forum.de",
        url="https://www.kona-forum.de",
        category="community",
        badge="DE • Kona",
        description="Dedicated Hyundai Kona community threads covering 8-inch Display Audio Gen2V wireless CarPlay/Android Auto fixes.",
        brands=("hyundai",),
        regions=("EU",),
    ),
    DisplayAudioResource(
        title="Tucson-Forum.de",
        url="https://www.tucson-forum.de",
        category="community",
        badge="DE • Tucson",
        description="Dedicated Hyundai Tucson community discussions on EUR.D2V software versions and dealer TSB updates.",
        brands=("hyundai",),
        regions=("EU",),
    ),
    DisplayAudioResource(
        title="Hyundai-Club.eu",
        url="https://www.hyundai-club.eu",
        category="community",
        badge="IT/EU • Forum",
        description="European Hyundai owners forum tracking EUR.D2V Display Audio versions and dealer update experiences.",
        brands=("hyundai",),
        regions=("EU",),
    ),
    DisplayAudioResource(
        title="KiaClub.it",
        url="https://www.kiaclub.it",
        category="community",
        badge="IT • Forum",
        description="Italian Kia owners community covering Display Audio Gen2V (D2V) firmware updates and compatibility.",
        brands=("kia",),
        regions=("EU",),
    ),
    # Brazil
    DisplayAudioResource(
        title="Clube HB20 Brasil",
        url="https://clubehb20.com.br",
        category="community",
        badge="BR • BlueMedia",
        description="Brazilian Hyundai HB20 / Creta community with dedicated BlueMedia & Display Audio update tutorials.",
        brands=("hyundai",),
        regions=("BR",),
    ),
    # India
    DisplayAudioResource(
        title="Team-BHP India",
        url="https://www.team-bhp.com",
        category="community",
        badge="IN • Forum",
        description="Largest Indian automotive forum with extensive DIY threads for Creta, Venue, Seltos, Sonet, and Carens infotainment & Display Audio updates.",
        brands=("hyundai", "kia"),
        regions=("IN",),
    ),
    # Indonesia
    DisplayAudioResource(
        title="SerayaMotor Indonesia",
        url="https://www.serayamotor.com",
        category="community",
        badge="ID • Forum",
        description="Major Indonesian automotive community covering Hyundai Creta, Stargazer, Santa Fe, and Kia head unit firmware discussions.",
        brands=("hyundai", "kia"),
        regions=("ID",),
    ),
    # Singapore
    DisplayAudioResource(
        title="MyCarForum Singapore",
        url="https://www.mycarforum.com",
        category="community",
        badge="SG • Forum",
        description="Largest Singapore car owners community covering Hyundai/Kia head units, CarPlay/Android Auto, and dealer service updates.",
        brands=("hyundai", "kia"),
        regions=("SG",),
    ),
    # Japan
    DisplayAudioResource(
        title="Minkara Carview Japan",
        url="https://minkara.carview.co.jp",
        category="community",
        badge="JP • Community",
        description="Major Japanese car owner community with Hyundai IONIQ 5, Kona, and Nexo maintenance and software update logs.",
        brands=("hyundai",),
        regions=("JP",),
    ),
    # Russia
    DisplayAudioResource(
        title="Drive2.ru",
        url="https://www.drive2.ru",
        category="community",
        badge="RU • Community",
        description="Extensive owner logs covering RUS.D2V / D2VAMN Display Audio updates for Solaris, Creta, Rio, Seltos, Sportage, and Tucson.",
        brands=("hyundai", "kia", "genesis"),
        regions=("RU",),
    ),
    # Turkey
    DisplayAudioResource(
        title="Hyundai Club Türkiye",
        url="https://www.hyundaiclubtr.com",
        category="community",
        badge="TR • Forum",
        description="Turkish Hyundai owners forum with active i20, Bayon, Tucson, and Elantra Display Audio / multimedia update threads.",
        brands=("hyundai",),
        regions=("TR",),
    ),
    DisplayAudioResource(
        title="Kia Club Türkiye",
        url="https://www.kiaclubtr.com",
        category="community",
        badge="TR • Forum",
        description="Turkish Kia owners community covering Ceed, Stonic, Sportage, and Picanto multimedia software updates.",
        brands=("kia",),
        regions=("TR",),
    ),
    DisplayAudioResource(
        title="DonanımHaber Oto",
        url="https://forum.donanimhaber.com",
        category="community",
        badge="TR • Tech/Auto",
        description="Large Turkish tech and automotive forum with Hyundai/Kia Display Audio and CarPlay update discussions.",
        brands=("hyundai", "kia"),
        regions=("TR",),
    ),
    # ANZ / Middle East / Americas / Global English forums
    DisplayAudioResource(
        title="Hyundai-Forums.com",
        url="https://www.hyundai-forums.com",
        category="community",
        badge="Global • Forum",
        description="Large international Hyundai owners forum covering NZ, Middle East, LATAM, and global Display Audio Gen1/Gen2V updates.",
        brands=("hyundai",),
        regions=("NZ", "ME", "BR", "MX", "US", "CA", "AU"),
    ),
    DisplayAudioResource(
        title="Kia-Forums.com",
        url="https://www.kia-forums.com",
        category="community",
        badge="Global • Forum",
        description="Large international Kia owners forum covering NZ, Middle East, LATAM, and global Display Audio Gen2V updates.",
        brands=("kia",),
        regions=("NZ", "ME", "BR", "MX", "US", "CA", "AU"),
    ),
    # Cross-region technical & reference resources
    DisplayAudioResource(
        title="Menaco Platform Guide",
        url="https://menaco.co",
        category="community",
        badge="Reference",
        description="Reference guide for identifying head unit generations (D2V vs Gen5 / Gen5W / ccNC) from the SW Ver. string.",
        brands=("hyundai", "kia", "genesis"),
        regions=(),
    ),
    DisplayAudioResource(
        title="4PDA (D-Audio Gen2)",
        url="https://4pda.to",
        category="community",
        badge="Tech • D2V",
        description="In-depth technical thread on Hyundai Mobis D-Audio Gen2 / Gen2V (RUS/EUR/USA) firmware structure, USB 2.0 FAT32 guides, and engineering menus.",
        brands=("hyundai", "kia"),
        regions=("EU", "RU", "TR"),
    ),
    DisplayAudioResource(
        title="XDA Forums",
        url="https://xdaforums.com",
        category="community",
        badge="Tech • Forum",
        description="Technical discussions on Hyundai/Kia D2V head units, engineering mode, and variant coding.",
        brands=("hyundai", "kia"),
        regions=("EU", "RU", "TR", "US", "CA", "AU", "IN"),
    ),
    DisplayAudioResource(
        title="Xakcop DAUDIO Research",
        url="https://xakcop.com",
        category="community",
        badge="Architecture",
        description="Technical documentation on Hyundai/Kia DAUDIO / DAUDIOPLUS_M firmware structure and OTA signing.",
        brands=("hyundai", "kia"),
        regions=("EU", "RU"),
    ),
    DisplayAudioResource(
        title="Reddit r/Hyundai",
        url="https://www.reddit.com/r/Hyundai",
        category="community",
        badge="Community",
        description="Global owner discussions on Display Audio Gen2V (D2V) updates, TSB numbers, and wireless projection fixes.",
        brands=("hyundai",),
        regions=(),
    ),
    DisplayAudioResource(
        title="Reddit r/kia",
        url="https://www.reddit.com/r/kia",
        category="community",
        badge="Community",
        description="Global owner discussions on Kia Display Audio Gen2V updates and regional TSBs.",
        brands=("kia",),
        regions=(),
    ),
    DisplayAudioResource(
        title="Reddit r/GenesisMotors",
        url="https://www.reddit.com/r/GenesisMotors",
        category="community",
        badge="Community",
        description="Genesis owners community covering infotainment and audio software updates.",
        brands=("genesis",),
        regions=(),
    ),
)

# Backwards-compatible alias
EU_DISPLAY_AUDIO_RESOURCES = REGIONAL_DISPLAY_AUDIO_RESOURCES

PUBLIC_DISPLAY_AUDIO_REGIONS: tuple[dict[str, str], ...] = (
    {"code": "US", "label": "United States (US)", "note": "53 Hyundai / 41 Kia / 1 Genesis"},
    {"code": "CA", "label": "Canada (CA)", "note": "19 Hyundai / 35 Kia"},
    {"code": "AU", "label": "Australia (AU)", "note": "18 Hyundai / 31 Kia (Gen2V)"},
    {"code": "KR", "label": "South Korea (KR)", "note": "2 Hyundai / 4 Kia (KOR.D2V)"},
)

_REGION_SUMMARIES: dict[str, str] = {
    "EU": (
        "Hyundai Motor Group does not publish public consumer Display Audio (EUR.D2V / Gen2V) "
        "downloads on update.*.com for Europe. Official EUR.D2V updates are distributed via "
        "European dealer service portals (TSBs). Use the official service portals or verified "
        "European community resources below."
    ),
    "NZ": (
        "No standalone Display Audio notice is currently published on the New Zealand portal. "
        "Check the official NZ portal/service channels below, or compare with Australia (AU), "
        "which publishes official Display Audio Gen2V packages for neighboring ANZ specs."
    ),
    "ME": (
        "No public Display Audio packages are published on the Middle East update portal. "
        "Check the official Middle East portal, local UAE/KSA distributors, or Hyundai/Kia Global Service portals below."
    ),
    "BR": (
        "No public standalone Display Audio (.zip) packages are published on the Brazil update portal. "
        "Use Hyundai/Kia Brasil official channels for BlueMedia / infotainment service bulletins or check Clube HB20 below."
    ),
    "MX": (
        "No public Display Audio packages are published on the Mexico update portal. "
        "Check the official Mexico / North America TechInfo portals below (US and CA catalogs are the closest regional references)."
    ),
    "IN": (
        "No public standalone Display Audio packages are published on the India update portal. "
        "Check Hyundai/Kia India official portals or Team-BHP DIY infotainment threads below."
    ),
    "ID": (
        "No public Display Audio packages are published on the Indonesia update portal. "
        "Check Hyundai/Kia Indonesia official channels or SerayaMotor head unit discussions below."
    ),
    "SG": (
        "No public Display Audio packages are published on the Singapore update portal. "
        "Check Hyundai/Kia Singapore official portals or MyCarForum discussions below."
    ),
    "JP": (
        "No public Display Audio packages are published on the Japan update portal (only Navigation & Built-in Cam updates). "
        "Check Hyundai Mobility Japan official portals or Minkara owner logs below."
    ),
    "RU": (
        "No public Display Audio packages are published on the Russia update portal. "
        "Check the official RU portal or the 4PDA D-Audio Gen2 / Drive2 technical communities below."
    ),
    "TR": (
        "No public Display Audio packages are published on the Türkiye update portal. "
        "Official dealer TSBs are hosted on European GSW / Kia Hotline; see Turkish club forums below."
    ),
}


def get_display_audio_resources(brand: str, region: str = "EU") -> dict[str, object]:
    """Return curated regional Display Audio resources filtered for the given brand and region."""
    normalized_brand = brand.lower().strip()
    if normalized_brand not in PORTAL_HOSTS:
        raise ValueError(f"Unsupported brand: {brand}")

    resolved_region = (region or "EU").upper().strip()

    official: list[dict[str, str]] = []
    portal_path = OFFICIAL_PORTAL_PATHS.get((normalized_brand, resolved_region))
    if portal_path:
        brand_title = normalized_brand.capitalize()
        official.append(
            {
                "title": f"Official {brand_title} Update Portal ({resolved_region})",
                "url": f"{PORTAL_HOSTS[normalized_brand]}{portal_path}",
                "category": "official",
                "badge": f"Official {resolved_region}",
                "description": (
                    f"Official {brand_title} regional infotainment & software update website for {resolved_region} "
                    "(notices, guides, and official Navigation Updater downloads)."
                ),
            }
        )

    for res in REGIONAL_DISPLAY_AUDIO_RESOURCES:
        if normalized_brand not in res.brands:
            continue
        if res.regions and resolved_region not in res.regions:
            continue
        if res.category == "official":
            official.append(res.to_dict())

    # Regional-specific communities first, followed by global reference/community links
    regional_community = [
        res.to_dict()
        for res in REGIONAL_DISPLAY_AUDIO_RESOURCES
        if res.category == "community"
        and normalized_brand in res.brands
        and res.regions
        and resolved_region in res.regions
    ]
    global_community = [
        res.to_dict()
        for res in REGIONAL_DISPLAY_AUDIO_RESOURCES
        if res.category == "community"
        and normalized_brand in res.brands
        and not res.regions
    ]
    community = regional_community + global_community

    summary = _REGION_SUMMARIES.get(
        resolved_region,
        (
            f"Official public Display Audio packages are currently published for US, CA, AU, and KR. "
            f"Explore official portals and community resources for {resolved_region} below."
        ),
    )

    return {
        "brand": normalized_brand,
        "region": resolved_region,
        "summary": summary,
        "cross_region_warning": (
            "Cross-region flashing (e.g., installing US/AU D2V packages onto a different region's unit) "
            "is entirely at your own risk and may affect DAB/FM frequency steps, languages, "
            "or be rejected by the head unit."
        ),
        "public_regions": list(PUBLIC_DISPLAY_AUDIO_REGIONS),
        "official_portals": official,
        "community_resources": community,
    }


@dataclass(frozen=True)
class DisplayAudioModel:
    """Normalized Display Audio (non-navigation) firmware entry."""

    model: str
    name: str
    version: str
    versions: list[str]
    platform: str
    dvs: str
    brand: str
    region: str
    download_url: str
    image_url: str = ""
    platform_image_url: str = ""
    years: str = ""
    generation: str = ""

    def matches_sw_version(self, sw_ver: str) -> bool:
        """Return True if `sw_ver` matches this Display Audio model's version or prefix."""
        needle = sw_ver.strip().upper()
        if not needle:
            return False
        candidates = self.versions or ([self.version] if self.version else [])
        for ver in candidates:
            v_upper = ver.upper()
            if needle == v_upper or needle in v_upper:
                return True
            parts = v_upper.split(".")
            if len(parts) >= 3:
                prefix = ".".join(parts[:3]) + "."
                if needle.startswith(prefix):
                    return True
        return False

    def to_dict(self) -> dict[str, object]:
        return {
            "model": self.model,
            "name": self.name,
            "version": self.version,
            "versions": self.versions,
            "sw_ver_idxs": [],
            "platform": self.platform,
            "dvs": self.dvs,
            "brand": self.brand,
            "region": self.region,
            "download_code": "",
            "download_url": self.download_url,
            "image_url": self.image_url,
            "platform_image_url": self.platform_image_url,
            "years": self.years,
            "generation": self.generation,
            "source": "display_audio",
        }


def _slugify(name: str, mcd: object) -> str:
    slug = re.sub(r"[^A-Za-z0-9]+", "_", name).strip("_")
    if slug and mcd:
        return f"{slug}_{mcd}"
    return slug or str(mcd or "model")


@dataclass(frozen=True)
class LatInfoMeta:
    """Cached metadata extracted per `mcode` from brand `latInfo` JSON."""

    image_url: str = ""
    platform_image_url: str = ""
    gen_name: str = ""
    pfm_code: str = ""


_YEAR_RANGE_RE = re.compile(r"\b(19\d{2}|20\d{2})\s*[~\-–]\s*(19\d{2}|20\d{2}|\d{2})\b")
_SINGLE_YEAR_RE = re.compile(r"\b(19\d{2}|20\d{2})\b")


def extract_years(*names: str) -> str:
    """Extract normalized model years (e.g. '2021–2025' or '2026') from candidate names."""
    for name in names:
        text = str(name or "").strip()
        if not text:
            continue
        m = _YEAR_RANGE_RE.search(text)
        if m:
            start, end = m.group(1), m.group(2)
            if len(end) == 2:
                end = f"{start[:2]}{end}"
            return f"{start}–{end}"
        m_single = _SINGLE_YEAR_RE.search(text)
        if m_single:
            return m_single.group(1)
    return ""


def strip_years_from_name(name: str) -> str:
    """Remove year ranges or standalone 4-digit years from a vehicle display name."""
    cleaned = _YEAR_RANGE_RE.sub("", name)
    cleaned = _SINGLE_YEAR_RE.sub("", cleaned)
    cleaned = " ".join(cleaned.split()).strip(" -–~")
    return cleaned or name


def infer_generation(
    *,
    pfm_code: str = "",
    platform_code: str = "",
    version: str = "",
    default_platform: str = "",
) -> str:
    """Infer human-readable head unit generation from platform codes and SW version."""
    ver_upper = version.upper()
    pfm = pfm_code.upper().strip()
    pcode = platform_code.strip()

    if "CCNC_LITE" in ver_upper:
        return "ccNC Lite"
    if "CCNC" in ver_upper or pfm == "PFM23" or pcode == "23":
        return "ccNC"
    if "CCIC2" in ver_upper or pfm == "PFM25" or pcode == "25":
        return "ccIC27"
    if "CCIC" in ver_upper or pfm == "PFM22" or pcode == "22":
        return "ccIC"
    if pfm in ("PFM36", "PFM37") or pcode in ("36", "37"):
        return "Pleos Connect"
    if pfm in ("PFM00", "PFM01") or "D2V" in ver_upper or "DAUDIO" in ver_upper:
        return "Display Audio"
    if pfm == "PFM15" or pcode == "15":
        return "Premium Gen6"
    if pfm == "PFM19" or pcode == "19":
        return "Gen6"
    if pfm == "PFM16" or pcode == "16":
        return "Premium Gen5"
    if pfm in ("PFM13", "PFM14", "PFM20") or "S5W" in ver_upper or pcode in ("13", "14", "20"):
        return "Gen5W"
    if pfm == "PFM12" or pcode == "12":
        return "Gen5"
    if pfm in ("PFM09", "PFM11") or pcode in ("9", "11"):
        return "Compact Gen5"
    if pfm == "PFM10" or pcode == "10":
        return "Harman DIS2"
    if pfm in ("PFM07", "PFM08") or pcode in ("7", "8"):
        return "Gen4 / Gen5"
    if pfm == "PFM06" or pcode == "6":
        return "Premium Gen1"
    if pfm == "PFM05" or pcode == "5":
        return "Gen3"
    if pfm in ("PFM02", "PFM03", "PFM04") or pcode in ("2", "3", "4"):
        return "Gen1 / Gen2"
    if default_platform:
        return default_platform
    if pfm:
        return pfm
    return f"Gen ({pcode})" if pcode else ""


def _full_portal_url(portal: str, path: object) -> str:
    raw = str(path or "").strip()
    if not raw:
        return ""
    if raw.startswith("http"):
        return raw
    return f"{portal}{raw}"


def _extract_meta_map(
    portal: str, index_data: list[dict[str, object]]
) -> dict[str, LatInfoMeta]:
    """Map mcode (`mcd`) -> `LatInfoMeta` from latInfo JSON."""
    meta_map: dict[str, LatInfoMeta] = {}
    for category in index_data:
        for mdl in category.get("mdlList", []) or []:
            rep_img = _full_portal_url(portal, mdl.get("repImg"))
            for gen_rep in mdl.get("genRepList", []) or []:
                for gen in gen_rep.get("genList", []) or []:
                    car_img = _full_portal_url(portal, gen.get("carImg")) or rep_img
                    gen_nm = " ".join(str(gen.get("genNm") or "").split())
                    for grp in gen.get("genGrp", []) or []:
                        mcd = str(grp.get("mcd") or "").strip()
                        if not mcd:
                            continue
                        pfm_img = _full_portal_url(portal, grp.get("img"))
                        pfm_cd = str(grp.get("pfmCd") or "").strip()
                        meta_map[mcd] = LatInfoMeta(
                            image_url=car_img,
                            platform_image_url=pfm_img,
                            gen_name=gen_nm,
                            pfm_code=pfm_cd,
                        )
    return meta_map


_meta_cache: dict[tuple[str, str], tuple[float, dict[str, LatInfoMeta]]] = {}


async def fetch_vehicle_meta(
    brand: str,
    region: str = "AUTO",
    *,
    http_client: httpx.AsyncClient | None = None,
    timeout: float = 15.0,
) -> dict[str, LatInfoMeta]:
    """Fetch cached `LatInfoMeta` keyed by `mcode`."""
    normalized_brand = brand.lower().strip()
    if normalized_brand not in PORTAL_HOSTS:
        return {}

    async with HmgClient(http_client=http_client, timeout=timeout) as hmg:
        resolved_region = await hmg.resolve_region(region)

    cache_key = (normalized_brand, resolved_region)
    cached = _meta_cache.get(cache_key)
    if cached and (time.monotonic() - cached[0]) < _CACHE_TTL_SECONDS:
        return cached[1]

    portal = PORTAL_HOSTS[normalized_brand]
    brand_code = BRAND_CODES[normalized_brand]
    lang = "KO" if resolved_region == "KR" else "EN"
    index_url = f"{portal}/s3/static/latInfo/{brand_code}/{resolved_region}/{lang}.json"

    own_client = http_client is None
    client = http_client or httpx.AsyncClient(
        timeout=httpx.Timeout(timeout),
        headers={"User-Agent": WEB_USER_AGENT},
        follow_redirects=True,
    )
    try:
        idx_resp = await client.get(index_url)
        if idx_resp.status_code != 200:
            _meta_cache[cache_key] = (time.monotonic(), {})
            return {}
        index_data = idx_resp.json()
        if not isinstance(index_data, list):
            _meta_cache[cache_key] = (time.monotonic(), {})
            return {}
        meta_map = _extract_meta_map(portal, index_data)
        _meta_cache[cache_key] = (time.monotonic(), meta_map)
        return meta_map
    finally:
        if own_client:
            await client.aclose()


async def fetch_vehicle_images(
    brand: str,
    region: str = "AUTO",
    *,
    http_client: httpx.AsyncClient | None = None,
    timeout: float = 15.0,
) -> dict[str, tuple[str, str]]:
    """Fetch cached `(car_image_url, platform_image_url)` keyed by `mcode`."""
    meta_map = await fetch_vehicle_meta(
        brand, region, http_client=http_client, timeout=timeout
    )
    return {mcd: (m.image_url, m.platform_image_url) for mcd, m in meta_map.items()}


def _extract_candidate_paths(
    index_data: list[dict[str, object]],
    *,
    include_all: bool = False,
) -> list[str]:
    paths: list[str] = []
    seen: set[str] = set()
    for category in index_data:
        for mdl in category.get("mdlList", []) or []:
            for gen_rep in mdl.get("genRepList", []) or []:
                for gen in gen_rep.get("genList", []) or []:
                    file_nm = str(gen.get("fileNm") or "")
                    if not file_nm or file_nm in seen:
                        continue
                    if include_all:
                        seen.add(file_nm)
                        paths.append(file_nm)
                        continue
                    grps = gen.get("genGrp", []) or []
                    is_display_audio = any(
                        str(g.get("pfmCd", "")) in ("PFM00", "PFM01")
                        or "pfm00" in str(g.get("img", "")).lower()
                        for g in grps
                    )
                    if is_display_audio:
                        seen.add(file_nm)
                        paths.append(file_nm)
    return paths


class _PopupTableParser(HTMLParser):
    """HTML table parser that tracks cell text, links, images, and rowspans."""

    def __init__(self) -> None:
        super().__init__()
        self._in_tr = False
        self._in_cell = False
        self.rows: list[list[dict[str, object]]] = []
        self._cur_row: list[dict[str, object]] = []
        self._cur_cell: dict[str, object] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        ad = dict(attrs)
        if tag == "tr":
            self._in_tr = True
            self._cur_row = []
        elif self._in_tr and tag in ("td", "th"):
            self._in_cell = True
            raw_rs = ad.get("rowspan") or "1"
            try:
                rowspan = max(1, int(raw_rs))
            except ValueError:
                rowspan = 1
            self._cur_cell = {
                "rowspan": rowspan,
                "text": "",
                "links": [],
                "imgs": [],
            }
        elif self._in_cell and self._cur_cell is not None:
            if tag == "a" and ad.get("href"):
                self._cur_cell["links"].append(ad["href"])  # type: ignore[union-attr]
            elif tag == "img" and ad.get("src"):
                self._cur_cell["imgs"].append(ad["src"])  # type: ignore[union-attr]

    def handle_data(self, data: str) -> None:
        if self._in_cell and self._cur_cell is not None:
            self._cur_cell["text"] = str(self._cur_cell["text"]) + data

    def handle_endtag(self, tag: str) -> None:
        if tag in ("td", "th") and self._in_cell and self._cur_cell is not None:
            self._cur_cell["text"] = " ".join(str(self._cur_cell["text"]).split())
            self._cur_row.append(self._cur_cell)
            self._cur_cell = None
            self._in_cell = False
        elif tag == "tr" and self._in_tr:
            if self._cur_row:
                self.rows.append(self._cur_row)
            self._cur_row = []
            self._in_tr = False


def _parse_legacy_popup_table(
    html: str,
    *,
    portal: str,
    brand: str,
    region: str,
) -> list[DisplayAudioModel]:
    """Parse an `updateNoticePopup2` HTML table into `DisplayAudioModel` entries."""
    parser = _PopupTableParser()
    parser.feed(html)
    if len(parser.rows) < 2:
        return []

    grid: list[list[dict[str, object]]] = []
    pending: dict[int, tuple[int, dict[str, object]]] = {}
    for row in parser.rows:
        out_row: list[dict[str, object]] = []
        col = 0
        it = iter(row)
        while True:
            if col in pending:
                rem, cell = pending[col]
                out_row.append(cell)
                if rem <= 1:
                    del pending[col]
                else:
                    pending[col] = (rem - 1, cell)
                col += 1
                continue
            try:
                cell = next(it)
            except StopIteration:
                break
            out_row.append(cell)
            rs = int(cell["rowspan"])  # type: ignore[arg-type]
            if rs > 1:
                pending[col] = (rs - 1, cell)
            col += 1
        grid.append(out_row)

    models: list[DisplayAudioModel] = []
    seen_ids: set[str] = set()
    for row in grid[1:]:
        if len(row) < 4:
            continue
        links = [
            str(u).strip()
            for u in (row[3].get("links") or [])  # type: ignore[union-attr]
            if isinstance(u, str) and str(u).strip().startswith("http")
        ]
        if not links:
            continue

        vehicle = str(row[0].get("text") or "").strip()
        model_label = str(row[1].get("text") or "").strip()
        version = str(row[2].get("text") or "").strip()
        imgs = row[0].get("imgs") or []
        image_url = _full_portal_url(portal, imgs[0]) if imgs else ""

        raw_name = model_label or vehicle or "Display Audio"
        clean_name = strip_years_from_name(raw_name)
        years = extract_years(model_label, vehicle)
        ver_prefix = version.split(".")[0] if version else ""
        model_id = _slugify(clean_name, ver_prefix)
        if model_id in seen_ids:
            model_id = _slugify(raw_name, version)
        seen_ids.add(model_id)

        dvs = "Gen2V" if "D2V" in version.upper() else "Display Audio"
        models.append(
            DisplayAudioModel(
                model=model_id,
                name=clean_name,
                version=version,
                versions=[version] if version else [],
                platform="Display Audio",
                dvs=dvs,
                brand=brand,
                region=region,
                download_url=links[0],
                image_url=image_url,
                platform_image_url="",
                years=years,
                generation=infer_generation(
                    version=version,
                    default_platform="Display Audio",
                ),
            )
        )
    return models


async def _fetch_legacy_notice_models(
    client: httpx.AsyncClient,
    *,
    portal: str,
    brand: str,
    region: str,
) -> list[DisplayAudioModel]:
    """Fetch Display Audio models from legacy portal `updateNoticeList` + `updateNoticePopup2`."""
    lang = LEGACY_NOTICE_LANGS.get(region, "EN")
    list_url = f"{portal}/{region}/{lang}/updateNoticeList"
    resp = await client.get(list_url)
    if resp.status_code != 200:
        return []

    notice_ids: list[str] = []
    seen_notices: set[str] = set()
    for _, notice_id, inner_html in _NOTICE_LINK_RE.findall(resp.text):
        title = " ".join(re.sub(r"<[^>]+>", " ", inner_html).split())
        if _DISPLAY_AUDIO_TITLE_RE.search(title) and notice_id not in seen_notices:
            seen_notices.add(notice_id)
            notice_ids.append(notice_id)

    if not notice_ids:
        return []

    models: list[DisplayAudioModel] = []
    for notice_id in notice_ids:
        popup_url = f"{portal}/{region}/{lang}/updateNoticePopup2/{notice_id}"
        pop_resp = await client.get(popup_url)
        if pop_resp.status_code != 200:
            continue
        models.extend(
            _parse_legacy_popup_table(
                pop_resp.text,
                portal=portal,
                brand=brand,
                region=region,
            )
        )
    return models


async def fetch_display_audio_models(
    brand: str,
    region: str = "AUTO",
    *,
    http_client: httpx.AsyncClient | None = None,
    timeout: float = 30.0,
) -> tuple[str, list[DisplayAudioModel]]:
    """Fetch Display Audio (non-navigation) models from latInfo JSON or legacy notice popups."""
    normalized_brand = brand.lower().strip()
    if normalized_brand not in PORTAL_HOSTS:
        raise ValueError(f"Unsupported brand: {brand}")

    async with HmgClient(http_client=http_client, timeout=timeout) as hmg:
        resolved_region = await hmg.resolve_region(region)

    cache_key = (normalized_brand, resolved_region)
    cached = _models_cache.get(cache_key)
    if cached and (time.monotonic() - cached[0]) < _CACHE_TTL_SECONDS:
        return resolved_region, cached[1]

    portal = PORTAL_HOSTS[normalized_brand]
    brand_code = BRAND_CODES[normalized_brand]
    lang = "KO" if resolved_region == "KR" else "EN"
    index_url = f"{portal}/s3/static/latInfo/{brand_code}/{resolved_region}/{lang}.json"

    own_client = http_client is None
    client = http_client or httpx.AsyncClient(
        timeout=httpx.Timeout(timeout),
        headers={"User-Agent": WEB_USER_AGENT},
        follow_redirects=True,
    )
    try:
        idx_resp = await client.get(index_url)
        if idx_resp.status_code in (403, 404):
            # Regions still on the legacy portal (e.g. AU) return 403/404 for static latInfo;
            # check their legacy Display Audio notice popup2 table instead.
            legacy_models = await _fetch_legacy_notice_models(
                client,
                portal=portal,
                brand=normalized_brand,
                region=resolved_region,
            )
            _models_cache[cache_key] = (time.monotonic(), legacy_models)
            return resolved_region, legacy_models

        idx_resp.raise_for_status()
        index_data = idx_resp.json()
        if not isinstance(index_data, list):
            return resolved_region, []

        meta_by_mcd = _extract_meta_map(portal, index_data)
        _meta_cache[cache_key] = (time.monotonic(), meta_by_mcd)

        detail_paths = _extract_candidate_paths(index_data)
        if not detail_paths and resolved_region == "KR":
            # In KR, Display Audio (KOR.D2V) direct zip links are nested inside PFM11/PFM14
            # detail JSONs rather than tagged with PFM00/PFM01.
            detail_paths = _extract_candidate_paths(index_data, include_all=True)

        if not detail_paths:
            _models_cache[cache_key] = (time.monotonic(), [])
            return resolved_region, []

        sem = asyncio.Semaphore(12)

        async def _load_detail(path: str) -> list[DisplayAudioModel]:
            async with sem:
                url = path if path.startswith("http") else f"{portal}{path}"
                resp = await client.get(url)
                if resp.status_code != 200:
                    return []
                payload = resp.json()
                gen_nm = " ".join(str(payload.get("genNm", "")).split())
                found: list[DisplayAudioModel] = []
                for sw in payload.get("swInfo", []) or []:
                    down_info = sw.get("downInfo") or []
                    http_urls = [u for u in down_info if isinstance(u, str) and u.startswith("http")]
                    if not http_urls:
                        continue
                    sw_vers = [str(v) for v in (sw.get("swVer") or []) if v]
                    version = sw_vers[0] if sw_vers else ""
                    mcd = str(sw.get("mcd", "")).strip()
                    meta = meta_by_mcd.get(mcd)
                    platform_str = str(sw.get("pfmNm") or "Display Audio")
                    raw_dvs = str(sw.get("dvs") or "").strip()
                    if "D2V" in version.upper() and raw_dvs.upper() in ("", "KOR", "KR", "AUS", "AU"):
                        raw_dvs = "Gen2V"
                    slug_source = gen_nm
                    if version and not re.search(r"[A-Za-z]", slug_source):
                        slug_source = f"{version.split('.')[0]}_{slug_source}"
                    found.append(
                        DisplayAudioModel(
                            model=_slugify(slug_source, sw.get("mcd", "")),
                            name=strip_years_from_name(gen_nm) if gen_nm else "Display Audio",
                            version=version,
                            versions=sw_vers,
                            platform=platform_str,
                            dvs=raw_dvs,
                            brand=normalized_brand,
                            region=resolved_region,
                            download_url=http_urls[0],
                            image_url=meta.image_url if meta else "",
                            platform_image_url=meta.platform_image_url if meta else "",
                            years=extract_years(meta.gen_name if meta else "", gen_nm),
                            generation=infer_generation(
                                pfm_code=meta.pfm_code if meta else "",
                                version=version,
                                default_platform=platform_str,
                            ),
                        )
                    )
                return found

        results = await asyncio.gather(*[_load_detail(p) for p in detail_paths])
        models = [item for sublist in results for item in sublist]
        _models_cache[cache_key] = (time.monotonic(), models)
        return resolved_region, models
    finally:
        if own_client:
            await client.aclose()


def _safe_extract_zip(zip_path: Path, output_dir: Path) -> int:
    """Extract a Display Audio zip safely into `output_dir` without path traversal."""
    base = output_dir.resolve()
    count = 0
    with zipfile.ZipFile(zip_path, "r") as zf:
        for member in zf.infolist():
            target = (base / member.filename).resolve()
            if target != base and base not in target.parents:
                raise RuntimeError(f"Unsafe zip entry path: {member.filename}")
            if member.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(member, "r") as src, open(target, "wb") as dst:
                while True:
                    buf = src.read(1024 * 1024)
                    if not buf:
                        break
                    dst.write(buf)
            count += 1
    return count


async def download_display_audio(
    *,
    url: str,
    model_name: str,
    output_dir: Path,
    log_cb: Callable[[str], None],
    progress_cb: Callable[[float], None],
    cancel_event: asyncio.Event,
) -> None:
    """Download a Display Audio `.zip` from Mobis CDN and extract it to `output_dir`."""
    output_dir.mkdir(parents=True, exist_ok=True)
    archive_name = Path(url.split("?")[0]).name or "display_audio.zip"
    zip_path = output_dir / archive_name
    partial = zip_path.with_name(zip_path.name + ".part")
    existing = partial.stat().st_size if partial.exists() else 0

    log_cb(f"Downloading Display Audio package for {model_name}...")
    log_cb(f"Source: {url}")

    async with httpx.AsyncClient(
        timeout=httpx.Timeout(120.0, connect=30.0),
        headers={"User-Agent": WEB_USER_AGENT},
        follow_redirects=True,
    ) as client:
        for attempt in range(1, 4):
            if cancel_event.is_set():
                raise DownloadCancelledError()
            try:
                existing = partial.stat().st_size if partial.exists() else 0
                headers = {"Range": f"bytes={existing}-"} if existing > 0 else {}
                async with client.stream("GET", url, headers=headers) as resp:
                    if resp.status_code == 416 and existing > 0:
                        partial.replace(zip_path)
                        break
                    resp.raise_for_status()
                    total = int(resp.headers.get("Content-Length", "0"))
                    if resp.status_code == 206 and existing > 0:
                        total += existing
                        mode = "ab"
                    else:
                        existing = 0
                        mode = "wb"

                    with open(partial, mode) as fh:
                        async for chunk in resp.aiter_bytes(chunk_size=65536):
                            if cancel_event.is_set():
                                raise DownloadCancelledError()
                            fh.write(chunk)
                            existing += len(chunk)
                            if total > 0:
                                progress_cb(min(95.0, existing * 95.0 / total))
                partial.replace(zip_path)
                break
            except DownloadCancelledError:
                raise
            except Exception as exc:
                if attempt == 3:
                    raise RuntimeError(
                        f"Failed downloading {archive_name}: {exc}"
                    ) from exc
                log_cb(f"Retry {attempt}/3 for {archive_name}: {exc}")
                await asyncio.sleep(1.5 * attempt)

    log_cb(f"Extracting {archive_name} to {output_dir}...")
    extracted = await asyncio.to_thread(_safe_extract_zip, zip_path, output_dir)
    zip_path.unlink(missing_ok=True)
    progress_cb(100.0)
    log_cb(f"Extracted {extracted} file(s). Copy contents to a FAT32 USB drive.")


async def search_by_vin(
    *,
    brand: str,
    region: str,
    vin: str,
    http_client: httpx.AsyncClient | None = None,
    timeout: float = 30.0,
) -> dict[str, object]:
    """Query the brand's official `/api/search/vin` endpoint for a 17-char VIN."""
    normalized_brand = brand.lower().strip()
    if normalized_brand not in PORTAL_HOSTS:
        raise ValueError(f"Unsupported brand: {brand}")

    cleaned_vin = vin.strip().upper()
    if not re.fullmatch(r"[A-Z0-9]{17}", cleaned_vin):
        raise ValueError("VIN must be exactly 17 alphanumeric characters.")

    async with HmgClient(http_client=http_client, timeout=timeout) as hmg:
        resolved_region = await hmg.resolve_region(region)

    if resolved_region not in VIN_SUPPORTED_REGIONS:
        supported_list = ", ".join(sorted(VIN_SUPPORTED_REGIONS))
        return {
            "found": False,
            "vin": cleaned_vin,
            "brand": normalized_brand,
            "region": resolved_region,
            "status": 4104,
            "message": f"Official VIN lookup is not supported for region {resolved_region} (supported: {supported_list}).",
            "models": [],
        }

    portal = PORTAL_HOSTS[normalized_brand]
    brand_code = BRAND_CODES[normalized_brand]
    lang = "KO" if resolved_region == "KR" else "EN"

    own_client = http_client is None
    client = http_client or httpx.AsyncClient(
        timeout=httpx.Timeout(timeout),
        headers={"User-Agent": WEB_USER_AGENT},
        follow_redirects=True,
    )
    try:
        resp = await client.post(
            f"{portal}/api/search/vin",
            json={
                "commonCode": {"brand": brand_code, "reg": resolved_region, "lang": lang},
                "vin": cleaned_vin,
            },
            headers={"Content-Type": "application/json", "Accept": "application/json"},
        )
        resp.raise_for_status()
        payload = resp.json()
    finally:
        if own_client:
            await client.aclose()

    status = int(payload.get("status", 0) or 0)
    data = payload.get("data")
    raw_msg = " ".join(re.sub(r"<[^>]+>", " ", str(payload.get("message", ""))).split())
    if status != 200 or not data:
        if resolved_region != "KR" and (status == 4413 or re.search(r"[\uac00-\ud7a3]", raw_msg)):
            raw_msg = "No vehicle matching this VIN was found for this brand/region."
        return {
            "found": False,
            "vin": cleaned_vin,
            "brand": normalized_brand,
            "region": resolved_region,
            "status": status,
            "message": raw_msg or "No public update found for this VIN.",
            "models": [],
        }

    items = data if isinstance(data, list) else [data]
    models: list[dict[str, object]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        gen_nm = " ".join(str(item.get("genNm") or item.get("carNm") or cleaned_vin).split())
        sw_list = item.get("swInfo") or []
        if sw_list:
            for sw in sw_list:
                down_info = sw.get("downInfo") or []
                http_urls = [u for u in down_info if isinstance(u, str) and u.startswith("http")]
                sw_vers = [str(v) for v in (sw.get("swVer") or []) if v]
                models.append(
                    {
                        "model": _slugify(gen_nm, sw.get("mcd", "")),
                        "name": gen_nm,
                        "version": sw_vers[0] if sw_vers else "",
                        "platform": str(sw.get("pfmNm") or ""),
                        "dvs": str(sw.get("dvs") or ""),
                        "source": "display_audio" if http_urls else "navigation",
                        "download_url": http_urls[0] if http_urls else "",
                    }
                )
        else:
            models.append(
                {
                    "model": str(item.get("destPath") or item.get("carNo") or gen_nm),
                    "name": gen_nm,
                    "version": str(item.get("swVer") or ""),
                    "platform": str(item.get("pfmNm") or ""),
                    "dvs": str(item.get("dvs") or ""),
                    "source": "navigation",
                    "download_url": "",
                }
            )

    return {
        "found": len(models) > 0,
        "vin": cleaned_vin,
        "brand": normalized_brand,
        "region": resolved_region,
        "status": status,
        "message": raw_msg or "Vehicle found.",
        "models": models,
    }
