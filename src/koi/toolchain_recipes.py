"""How koi adds a language version to the agent image: one table of recipes, and the Dockerfile steps made from it.

Every address and checksum here was downloaded and compared once; a version without a row is refused, never guessed.
A new row needs an exact version, the project's own download place over HTTPS and the SHA-256 of the file. Pure."""
from __future__ import annotations

from dataclasses import dataclass

from koi import toolchain_spec as spec

HOME = "/opt/koi"  # where source builds and Node go; Java goes where Debian puts it, other tools look there
AMD, ARM = "amd64", "arm64"  # as `dpkg --print-architecture` says it
ANY = "any"  # source code


@dataclass(frozen=True)
class Download:
    url: str
    sha256: str


@dataclass(frozen=True)
class Recipe:
    language: str
    release: str  # what a project asks for and the commands carry: 6, 2.7, 5.6
    version: str  # the exact one
    origin: str  # who publishes it
    files: dict[str, Download]  # by processor, or ANY
    says: str  # what its version command prints
    openssl: str = ""  # the OpenSSL its code still compiles with; Debian's is too new for it

    @property
    def key(self) -> str:
        return f"{self.language}-{self.release}"

    @property
    def name(self) -> str:
        return f"{spec.NAMES[self.language]} {self.release}"

    @property
    def command(self) -> str:
        """The versioned name, which is there whatever the default is."""
        return f"{self.language}{self.release}"

    @property
    def folder(self) -> str:
        return f"/usr/lib/jvm/java-{self.release}" if self.language == "java" else f"{HOME}/{self.key}"

    @property
    def release_numbers(self) -> spec.Version:
        return tuple(int(p) for p in self.release.split("."))


def _temurin(major: int, tag: str, file: str, amd: str, arm: str) -> dict[str, Download]:
    base = f"https://github.com/adoptium/temurin{major}-binaries/releases/download/{tag}/OpenJDK{major}U-jdk"
    return {AMD: Download(f"{base}_x64_linux_hotspot_{file}.tar.gz", amd),
            ARM: Download(f"{base}_aarch64_linux_hotspot_{file}.tar.gz", arm)}


def _node(version: str, amd: str, arm: str) -> dict[str, Download]:
    base = f"https://nodejs.org/dist/v{version}/node-v{version}-linux"
    return {AMD: Download(f"{base}-x64.tar.xz", amd), ARM: Download(f"{base}-arm64.tar.xz", arm)}


_AZUL = "https://cdn.azul.com/zulu/bin/"
RECIPES = (
    Recipe("java", "6", "6.0.119", "Azul Zulu", {AMD: Download(
        f"{_AZUL}zulu6.22.0.3-jdk6.0.119-linux_x64.tar.gz",
        "dd4765b45d9f1fc319a6e5be0bbc79371582daa8fd77872d51072f16deca2625")}, '"1.6.0'),
    Recipe("java", "7", "7.0.352", "Azul Zulu", {AMD: Download(
        f"{_AZUL}zulu7.56.0.11-ca-jdk7.0.352-linux_x64.tar.gz",
        "8a7387c1ed151474301b6553c6046f865dc6c1e1890bcf106acc2780c55727c8")}, '"1.7.0'),
    Recipe("java", "8", "8u392", "Eclipse Temurin", _temurin(
        8, "jdk8u392-b08", "8u392b08",
        "15d091e22aa0cad12a241acff8c1634e7228b9740f8d19634250aa6fe0c19a33",
        "70636c2fa4927913e9e869d471607a99d3a521c1fa3f3687b889c2acba67c493"), '"1.8.0'),
    Recipe("java", "11", "11.0.21", "Eclipse Temurin", _temurin(
        11, "jdk-11.0.21%2B9", "11.0.21_9",
        "60ea98daa09834fdd3162ca91ddc8d92a155ab3121204f6f643176ee0c2d0d5e",
        "8c3146035b99c55ab26a2982f4b9abd2bf600582361cf9c732539f713d271faf"), '"11.0.21'),
    Recipe("java", "17", "17.0.9", "Eclipse Temurin", _temurin(
        17, "jdk-17.0.9%2B9", "17.0.9_9",
        "7b175dbe0d6e3c9c23b6ed96449b018308d8fc94a5ecd9c0df8b8bc376c3c18a",
        "e2c5e26f8572544b201bc22a9b28f2b1a3147ab69be111cea07c7f52af252e75"), '"17.0.9'),
    Recipe("python", "2.7", "2.7.18", "python.org", {ANY: Download(
        "https://www.python.org/ftp/python/2.7.18/Python-2.7.18.tar.xz",
        "b62c0e7937551d0cc02b8fd5cb0f544f9405bafc9a54d3808ed4594812edef43")}, "Python 2.7.18", "1.1.1w"),
    Recipe("python", "3.6", "3.6.15", "python.org", {ANY: Download(
        "https://www.python.org/ftp/python/3.6.15/Python-3.6.15.tar.xz",
        "6e28d7cdd6dd513dd190e49bca3972e20fcf455090ccf2ef3f1a227614135d91")}, "Python 3.6.15", "1.1.1w"),
    Recipe("php", "5.6", "5.6.40", "php.net", {ANY: Download(
        "https://www.php.net/distributions/php-5.6.40.tar.xz",
        "1369a51eee3995d7fbd1c5342e5cc917760e276d561595b6052b21ace2656d1c")}, "PHP 5.6.40", "1.0.2u"),
    Recipe("php", "7.4", "7.4.33", "php.net", {ANY: Download(
        "https://www.php.net/distributions/php-7.4.33.tar.xz",
        "924846abf93bc613815c55dd3f5809377813ac62a9ec4eb3778675b82a27b927")}, "PHP 7.4.33", "1.1.1w"),
    Recipe("node", "14", "14.21.3", "nodejs.org", _node(
        "14.21.3", "05c08a107c50572ab39ce9e8663a2a2d696b5d262d5bd6f98d84b997ce932d9a",
        "f06642bfcf0b8cc50231624629bec58b183954641b638e38ed6f94cd39e8a6ef"), "v14.21.3"),
    Recipe("node", "16", "16.20.2", "nodejs.org", _node(
        "16.20.2", "874463523f26ed528634580247f403d200ba17a31adf2de98a7b124c6eb33d87",
        "e88d86154d1ce53dc52fd74d79d4bfdf0b05f58c0bb2639adfa36e9378b770c4"), "v16.20.2"),
    Recipe("node", "18", "18.20.8", "nodejs.org", _node(
        "18.20.8", "5467ee62d6af1411d46b6a10e3fb5cacc92734dbcef465fea14e7b90993001c9",
        "224e569dbe7b0ea4628ce383d9d482494b57ee040566583f1c54072c86d1116b"), "v18.20.8"),
)
OPENSSL = {
    "1.0.2u": Download("https://www.openssl.org/source/old/1.0.2/openssl-1.0.2u.tar.gz",
                       "ecd0c6ffb493dd06707d38b14bb4d8c2288bb7033735606569d8f90f89669d16"),
    "1.1.1w": Download("https://www.openssl.org/source/old/1.1.1/openssl-1.1.1w.tar.gz",
                       "cf3098950cb4d853ad95c0841f1f9c6d3dc102dccfcacd521d93925208b76ac8"),
}
# what the source builds link to; the libraries stay in the image, the built programs use them
_PACKAGES = {
    "python": ("zlib1g-dev", "libbz2-dev", "libreadline-dev", "libsqlite3-dev", "libffi-dev", "liblzma-dev",
               "libncurses-dev"),
    "php": ("pkg-config", "zlib1g-dev", "libxml2-dev", "libcurl4-gnutls-dev", "libzip-dev", "libonig-dev",
            "libsqlite3-dev", "libreadline-dev"),
}
_ALLOCATOR = "Objects/obmalloc.c"
_PHP_BOTH = ("--enable-mbstring --enable-bcmath --enable-pcntl --enable-sockets --with-mysqli=mysqlnd "
             "--with-pdo-mysql=mysqlnd --with-zlib --with-readline")


def by_key(key: str) -> Recipe | None:
    return next((r for r in RECIPES if r.key == key), None)


def defaults(recipes: list[Recipe]) -> list[Recipe]:
    """The recipe behind the plain command of each language: the oldest one. Never Node: the agent CLIs run on the
    image's own `node`."""
    first: dict[str, Recipe] = {}
    for r in sorted(recipes, key=lambda r: r.release_numbers):
        if r.language != "node":
            first.setdefault(r.language, r)
    return list(first.values())


_LOADED = "modules load"
_PHP_MODULES = "curl mbstring mysqli openssl pdo_mysql pdo_sqlite readline zip"
_NPM = {"14": "6.14", "16": "8.19", "18": "10.8"}


def _works(r: Recipe) -> tuple[list[str], str]:
    """More than its version: a build that left out a module, or crashes in one, still prints that."""
    return {
        "java": ([f"javac{r.release}", "-version"], f"javac {r.says.strip(chr(34))}"),
        "node": ([f"npm{r.release}", "--version"], _NPM.get(r.release, "")),
        "python": ([r.command, "-c", "import bz2, zlib, ssl, sqlite3, readline, ctypes, sys; ssl.create_default_context(); "
                                     f"sys.stdout.write('{_LOADED}')"], _LOADED),
        "php": ([r.command, "-r", f"foreach (explode(' ', '{_PHP_MODULES}') as $m) if (!extension_loaded($m)) "
                                  f"{{ echo \"no $m\"; exit(1); }} echo '{_LOADED}';"], _LOADED),
    }[r.language]


def checks(recipes: list[Recipe]) -> list[tuple[list[str], str]]:
    """(command, what it must print) for every version, every default command, and what a version is used for."""
    flag = {"java": "-version"}
    commands = [(r.command, r) for r in recipes] + [(r.language, r) for r in defaults(recipes)]
    return [([name, flag.get(r.language, "--version")], r.says) for name, r in commands] + [_works(r) for r in recipes]


# ------------------------------------------------------------------ Dockerfile steps
def _run(lines: list[str]) -> str:
    return "RUN set -eu; \\\n" + "; \\\n".join(f"    {line}" for line in lines)


def _fetch(what: str, files: dict[str, Download], folder: str) -> list[str]:
    """Download, compare, unpack. The build stops at a wrong checksum or a processor without a file."""
    if ANY in files:
        choose = [f"url='{files[ANY].url}'", f"sum={files[ANY].sha256}"]
    else:
        cases = " ".join(f"{cpu}) url='{f.url}'; sum={f.sha256} ;;" for cpu, f in files.items())
        choose = [f'case "$(dpkg --print-architecture)" in {cases} '
                  f'*) echo "koi has no {what} for this processor" >&2; exit 1 ;; esac']
    return [*choose, "curl -fsSL --proto '=https' --proto-redir '=https' --retry 3 -o /tmp/toolchain \"$url\"",
            'echo "$sum  /tmp/toolchain" | sha256sum -c -', f"mkdir -p {folder}",
            f"tar -xf /tmp/toolchain -C {folder} --strip-components=1 --no-same-owner", "rm /tmp/toolchain"]


def _openssl(version: str) -> str:
    folder = f"{HOME}/openssl-{version}"
    # 1.0.2 cannot be built in parallel. PHP looks in lib/<machine>, so that name leads to lib.
    old = version.startswith("1.0")
    jobs, options = ("", "no-shared") if old else (' -j"$(nproc)"', "no-shared no-tests")
    return (f"# OpenSSL {version} (openssl.org), only for the old versions below that cannot use Debian's\n" + _run([
        *_fetch(f"OpenSSL {version}", {ANY: OPENSSL[version]}, "/tmp/src"), "cd /tmp/src",
        f"./config {options} -fPIC --prefix={folder} --openssldir={folder}/ssl", f"make{jobs}", "make install_sw",
        # its own settings, so Debian's /etc/ssl/openssl.cnf stays as it is, but Debian's certificates
        f"mkdir -p {folder}/ssl", f"rm -rf {folder}/ssl/certs", f"ln -s /etc/ssl/certs {folder}/ssl/certs",
        f"ln -sf /etc/ssl/certs/ca-certificates.crt {folder}/ssl/cert.pem", "cd /",
        f'ln -s . "{folder}/lib/$(gcc -print-multiarch)"', "rm -rf /tmp/src"]))


def _link(r: Recipe, names: dict[str, str]) -> list[str]:
    return [f"ln -sf {r.folder}/bin/{target} /usr/local/bin/{name}" for name, target in names.items()]


def _java(r: Recipe, default: bool) -> list[str]:
    tools = ("java", "javac", "jar", "javadoc")
    names = {f"{t}{r.release}": t for t in tools} | ({t: t for t in tools} if default else {})
    return [*_fetch(r.name, r.files, r.folder), *_link(r, names)]


def _node_steps(r: Recipe, default: bool) -> list[str]:
    # npm and npx start `node` by name: a wrapper lets them find their own, not the one of the agent CLIs
    wrap = [f"printf '#!/bin/sh\\nPATH={r.folder}/bin:$PATH exec {r.folder}/bin/{t} \"$@\"\\n' > /usr/local/bin/{t}{r.release}"
            for t in ("npm", "npx")]
    return [*_fetch(r.name, r.files, r.folder), *_link(r, {f"node{r.release}": "node"}), *wrap,
            f"chmod 755 /usr/local/bin/npm{r.release} /usr/local/bin/npx{r.release}"]


def _python(r: Recipe, default: bool) -> list[str]:
    ssl = f"{HOME}/openssl-{r.openssl}"
    names = {f"python{r.release}": f"python{r.release}", f"pip{r.release}": f"pip{r.release}"}
    if r.release.startswith("2"):  # python3 stays Debian's: koi's own tools run on it
        names |= {"python2": f"python{r.release}", "pip2": f"pip{r.release}"}
    if default:
        names["python"] = f"python{r.release}"
    ucs4 = " --enable-unicode=ucs4" if r.release.startswith("2") else ""  # as Linux distributions built it
    # today's compilers expect memory in steps of 16 bytes and the allocator of 3.6 gives 8, which crashes (ctypes).
    # The same change as in 3.7 and in 2.7.18 (bpo-27987).
    align = [f"sed -i -E 's/^(#define ALIGNMENT +)8( |$)/\\116\\2/; s/^(#define ALIGNMENT_SHIFT +)3( |$)/\\14\\2/' {_ALLOCATOR}",
             f"grep -Eq '^#define ALIGNMENT +16' {_ALLOCATOR}", f"grep -Eq '^#define ALIGNMENT_SHIFT +4' {_ALLOCATOR}"] if r.release == "3.6" else []
    return [*_fetch(r.name, r.files, "/tmp/src"), "cd /tmp/src", *align,
            f"CPPFLAGS=-I{ssl}/include LDFLAGS=-L{ssl}/lib ./configure --prefix={r.folder} --with-ensurepip=install{ucs4}",
            'make -j"$(nproc)"', "make install", "cd /", "rm -rf /tmp/src", *_link(r, names)]


def _php(r: Recipe, default: bool) -> list[str]:
    ssl = f"{HOME}/openssl-{r.openssl}"
    if r.release.startswith("5"):  # finds libraries by folder, and curl.h only without the machine's name in the path
        before = ['ln -sfn "/usr/include/$(gcc -print-multiarch)/curl" /usr/local/include/curl']
        options = (f'--with-libdir="lib/$(gcc -print-multiarch)" --with-openssl={ssl} --with-curl --enable-zip')
        env = ""
    else:
        before, options = [], "--with-openssl --with-curl --with-zip"
        env = f"OPENSSL_CFLAGS=-I{ssl}/include OPENSSL_LIBS='-L{ssl}/lib -lssl -lcrypto' "
    tools = {"php": "php", "phpize": "phpize", "php-config": "php-config"}
    names = {f"{t}{r.release}": t for t in tools} | (tools if default else {})
    return [*_fetch(r.name, r.files, "/tmp/src"), *before, "cd /tmp/src",
            f"{env}./configure --prefix={r.folder} {_PHP_BOTH} {options}",
            'make -j"$(nproc)"', "make install", "cd /", "rm -rf /tmp/src", *_link(r, names)]


_STEPS = {"java": _java, "node": _node_steps, "python": _python, "php": _php}


def dockerfile(base: str, recipes: list[Recipe]) -> str:
    """The project's Dockerfile: the shared agent image `base` plus `recipes`."""
    recipes = sorted(recipes, key=lambda r: (list(spec.NAMES).index(r.language), r.release_numbers))
    plain = defaults(recipes)
    parts = [f"FROM {base}", "# koi reads this line: what agents are told, and what is checked after a build\n"
             f'LABEL koi.toolchains="{" ".join(r.key for r in recipes)}"']
    packages = sorted({p for r in recipes for p in _PACKAGES.get(r.language, ())})
    if packages:
        parts.append(_run(["apt-get update", "apt-get install -y --no-install-recommends " + " ".join(packages),
                           "rm -rf /var/lib/apt/lists/*"]))
    parts += [_openssl(v) for v in sorted({r.openssl for r in recipes if r.openssl})]
    for r in recipes:
        head = f"# {r.name}: {r.version} from {r.origin}, as `{r.command}`" + (f" and `{r.language}`" if r in plain else "")
        parts.append(f"{head}\n{_run(_STEPS[r.language](r, r in plain))}")
        if r.language == "java" and r in plain:
            parts.append(f"ENV JAVA_HOME={r.folder}")
    return "\n\n".join(parts) + "\n"
