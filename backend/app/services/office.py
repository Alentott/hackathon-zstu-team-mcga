"""Convert trusted local course documents to temporary, paginated PDF previews."""
import io
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
from xml.sax.saxutils import escape
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile

from app.errors import ApiError
from .pdf_extract import MAX_BYTES

_MODERN = {".docx": "word/document.xml", ".pptx": "ppt/presentation.xml"}
_LEGACY = {".doc": "WordDocument", ".ppt": "PowerPoint Document"}
_OLE = bytes.fromhex("d0cf11e0a1b11ae1")


def _converter():
    configured = os.environ.get("TRACEREVIEW_SOFFICE")
    if configured:
        return shutil.which(configured)
    for item in ("soffice", "libreoffice", "/Applications/LibreOffice.app/Contents/MacOS/soffice",
                 str(Path.home() / "Applications/LibreOffice.app/Contents/MacOS/soffice")):
        path = shutil.which(item)
        if path:
            return path
    return None


def _check(content, ext):
    bad = ApiError(415, "OFFICE_FORMAT", "文件与 Office 格式不符，请重新另存为 DOCX、PPTX 或 PDF")
    if content.startswith(_OLE):
        if "EncryptedPackage".encode("utf-16le") in content:
            raise ApiError(422, "OFFICE_ENCRYPTED", "请先移除文档密码，再导入")
        if ext not in _LEGACY or _LEGACY[ext].encode("utf-16le") not in content:
            raise bad
        if "VBA".encode("utf-16le") in content:
            raise ApiError(415, "OFFICE_MACRO", "不支持含宏的文档，请先导出 PDF")
        return
    if ext not in _MODERN or not content.startswith(b"PK\x03\x04"):
        raise bad
    try:
        with ZipFile(io.BytesIO(content)) as archive:
            parts = archive.infolist()
            if len(parts) > 4096 or sum(p.file_size for p in parts) > 100 * 1024**2:
                raise ApiError(413, "SOURCE_TOO_LARGE", "Office 内容过大，请按章节拆分")
            if _MODERN[ext] not in archive.namelist() or "[Content_Types].xml" not in archive.namelist():
                raise bad
            for part in parts:
                if part.flag_bits & 1 or part.filename.lower().endswith("vbaproject.bin"):
                    raise ApiError(415, "OFFICE_MACRO", "不支持加密或含宏的文档，请先导出 PDF")
    except (BadZipFile, ValueError, NotImplementedError):
        raise bad from None


def _run(executable, root, source):
    profile = root / "profile"
    user = profile / "user"
    user.mkdir(parents=True)
    (user / "registrymodifications.xcu").write_text(
        '<oor:items xmlns:oor="http://openoffice.org/2001/registry">'
        '<item oor:path="/org.openoffice.Office.Common/Security/Scripting">'
        '<prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop>'
        '<prop oor:name="DisableMacrosExecution" oor:op="fuse"><value>true</value></prop>'
        '</item></oor:items>', encoding="utf-8")
    env = {k: os.environ[k] for k in ("PATH", "LANG", "LC_ALL", "FONTCONFIG_FILE", "FONTCONFIG_PATH")
           if k in os.environ}
    env.update(HOME=str(root), TMPDIR=str(root), LANG=env.get("LANG") or "en_US.UTF-8")
    # macOS headless builds may have no usable CJK fontconfig fallback.
    cjk = Path("/System/Library/Fonts/Hiragino Sans GB.ttc")
    if sys.platform == "darwin" and cjk.is_file() and "FONTCONFIG_FILE" not in env:
        fonts = root / "fonts"
        fonts.mkdir()
        for font in [cjk, cjk.parent / "Supplemental/Arial.ttf", cjk.parent / "Supplemental/Arial Bold.ttf"]:
            if font.is_file():
                (fonts / font.name).symlink_to(font)
        config = root / "fonts.conf"
        config.write_text(f"<fontconfig><dir>{escape(str(fonts))}</dir>"
                          f"<cachedir>{escape(str(root / 'cache'))}</cachedir></fontconfig>")
        env["FONTCONFIG_FILE"] = str(config)
    with subprocess.Popen(
        [executable, "-env:UserInstallation=" + profile.as_uri(), "--headless", "--norestore",
         "--convert-to", "pdf", "--outdir", str(root), str(source)],
        cwd=root, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL, start_new_session=True,
    ) as proc:
        try:
            return proc.wait(timeout=40)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            raise ApiError(422, "OFFICE_TIMEOUT", "文档转换超时，请拆分或另存为 PDF") from None


def preview(content: bytes, filename: str) -> bytes:
    ext = Path(filename).suffix.lower()
    if ext not in _MODERN and ext not in _LEGACY:
        if ext and ext != ".pdf":
            raise ApiError(415, "UNSUPPORTED_MEDIA", "支持 PDF、PPT、PPTX、DOC 和 DOCX")
        return content
    if len(content) > MAX_BYTES:
        raise ApiError(413, "SOURCE_TOO_LARGE", "文件不能超过 10 MiB")
    _check(content, ext)
    executable = _converter()
    if not executable:
        raise ApiError(422, "OFFICE_UNAVAILABLE", "本机未找到 LibreOffice，请安装后重试，或导出 PDF 再上传")
    failed = ApiError(422, "OFFICE_CONVERSION", "转换失败，请检查密码、文件完整性或另存为 PDF")
    try:
        with TemporaryDirectory(prefix="tr-office-") as folder:
            root = Path(folder).resolve()
            src = root / ("course" + ext)
            src.write_bytes(content)
            pdf = root / "course.pdf"
            if _run(executable, root, src) or pdf.is_symlink() or not pdf.is_file():
                raise failed
            if pdf.stat().st_size > MAX_BYTES:
                raise ApiError(413, "SOURCE_TOO_LARGE", "转换后的 PDF 超过 10 MiB，请拆分")
            return pdf.read_bytes()
    except OSError:
        raise failed from None
