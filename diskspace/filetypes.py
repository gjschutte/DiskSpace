"""Sort files into the eight types the page has colours for."""

# The order is shared with static/app.js: a type is sent as its position here.
TYPES = ("video", "images", "audio", "documents", "code", "archives", "apps", "other")
APPS = TYPES.index("apps")
OTHER = TYPES.index("other")

_EXTENSIONS = {
    "video": "mp4 m4v mov avi mkv webm wmv flv mpg mpeg mts m2ts 3gp vob ogv braw r3d",
    "images": "jpg jpeg png gif heic heif webp tif tiff bmp svg ico icns raw dng cr2 cr3 nef arw "
              "orf rw2 raf psd psb ai eps xcf sketch fig avif jxl exr hdr aae",
    "audio": "mp3 m4a aac wav aif aiff flac ogg oga opus wma mid midi caf m4b m4p band logicx alac",
    "documents": "pdf doc docx xls xlsx ppt pptx pages numbers key txt rtf md odt ods odp epub mobi "
                 "azw azw3 csv tsv tex eml emlx msg ics vcf html htm",
    "code": "py pyi pyc ipynb js mjs cjs jsx ts tsx css scss sass less c h cc cpp hpp m mm swift rs "
            "go java class kt kts rb php pl sh zsh bash fish lua r jl scala cs fs vb sql json jsonl "
            "xml yaml yml toml ini cfg conf lock map vue svelte wasm o a rlib rmeta pack idx patch diff",
    "archives": "zip tar gz tgz bz2 xz zst 7z rar jar war whl dmg iso img sparseimage pkg xip deb rpm "
                "cab ipa apk qcow2 vmdk vdi vhd vhdx utm lz4 br",
    "apps": "app dylib so dll exe framework kext bundle plugin appex xpc car nib strings plist "
            "ttf otf ttc woff woff2 msi sys",
}
_BY_EXTENSION = {
    extension: TYPES.index(name)
    for name, extensions in _EXTENSIONS.items()
    for extension in extensions.split()
}
_BUNDLES = (".app", ".framework", ".kext", ".bundle", ".plugin", ".appex", ".xpc")


def file_type(name: str) -> int:
    _, dot, extension = name.rpartition(".")
    return _BY_EXTENSION.get(extension.lower(), OTHER) if dot else OTHER


def is_bundle(name: str) -> bool:
    """True for a program folder, whose whole contents count as apps."""
    return name.lower().endswith(_BUNDLES)
