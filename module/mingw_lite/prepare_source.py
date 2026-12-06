from hashlib import sha256
import logging
import os
from packaging.version import Version
from pathlib import Path
import re
import shutil
import subprocess

from .fetch import validate_and_download, check_and_extract, check_and_sync, patch, patch_done
from .path import ProjectPaths
from .profile import BranchProfile

def _binutils(ver: BranchProfile, paths: ProjectPaths, download_only: bool):
  urls = [
    f'https://ftpmirror.gnu.org/gnu/binutils/{paths.src_arx.binutils.name}',
    f'https://ftp.gnu.org/gnu/binutils/{paths.src_arx.binutils.name}',
  ]
  validate_and_download(paths.src_arx.binutils, urls)
  if download_only:
    return

  if check_and_extract(paths.src_dir.binutils, paths.src_arx.binutils):
    v = Version(ver.binutils)

    # Fix path corruption
    if v >= Version('2.46'):
      patch(paths.src_dir.binutils, paths.patch_dir / 'binutils' / 'fix-path-corruption_2.46.patch')
    elif v >= Version('2.43'):
      patch(paths.src_dir.binutils, paths.patch_dir / 'binutils' / 'fix-path-corruption_2.43.patch')
    else:
      # early implementation is so buggy that we simply ignore it
      # see below "Ingore long path"
      pass

    # Don't optimize out libtool wrapper magic
    patch(paths.src_dir.binutils, paths.patch_dir / 'binutils' / 'dont-optimize-out-libtool-wrapper-magic.patch')

    # Ignore long path
    if v >= Version('2.43'):
      if ver.min_os.major < 4:
        patch(paths.src_dir.binutils, paths.patch_dir / 'binutils' / 'ignore-long-path_9x.patch')
    else:
      patch(paths.src_dir.binutils, paths.patch_dir / 'binutils' / 'ignore-long-path_buggy.patch')

    # Disable development flag
    if v == Version('2.47'):
      patch(paths.src_dir.binutils, paths.patch_dir / 'binutils/disable-development-flag.patch')

    # Windres: avoid cmd quoting
    # by default, windres use pipe (_popen) to invoke cpp, which is roughly `cmd /c "path (to)/cpp" in.rc`.
    # it is almost impossible to quote correctly, and known to be broken in our test cases (< Vista).
    patch(paths.src_dir.binutils, paths.patch_dir / 'binutils/windres-avoid-cmd-quoting.patch')

    # Libdep: link to static libgcc
    # libutf8-musl:vfprintf -> libgcc_s:__udivmoddi4 (32-bit)
    patch(paths.src_dir.binutils, paths.patch_dir / 'binutils/libdep-link-to-static-libgcc.patch')

    patch_done(paths.src_dir.binutils)

def _expat(ver: BranchProfile, paths: ProjectPaths, download_only: bool):
  v = Version(ver.expat)
  tag = f'R_{v.major}_{v.minor}_{v.micro}'
  url = f'https://github.com/libexpat/libexpat/releases/download/{tag}/{paths.src_arx.expat.name}'
  validate_and_download(paths.src_arx.expat, [url])
  if download_only:
    return

  check_and_extract(paths.src_dir.expat, paths.src_arx.expat)
  patch_done(paths.src_dir.expat)

def _gcc(ver: BranchProfile, paths: ProjectPaths, download_only: bool):
  v = Version(ver.gcc)

  is_snapshot = re.search(r'-\d{8}$', ver.gcc)
  if is_snapshot:
    urls = [f'https://gcc.gnu.org/pub/gcc/snapshots/{ver.gcc}/{paths.src_arx.gcc.name}']
  else:
    urls = [
      f'https://ftpmirror.gnu.org/gnu/gcc/gcc-{ver.gcc}/{paths.src_arx.gcc.name}',
      f'https://ftp.gnu.org/gnu/gcc/gcc-{ver.gcc}/{paths.src_arx.gcc.name}',
    ]

  validate_and_download(paths.src_arx.gcc, urls)
  if download_only:
    return

  if check_and_extract(paths.src_dir.gcc, paths.src_arx.gcc):
    # Disable default utf8 manifest
    # We patch the CRT init objects, so GCC's manifest should be disabled.
    # But we want no `--disable-win32-utf8-manifest` in configure flags to avoid confusion.
    if not ver.utf8_thunk:
      patch(paths.src_dir.gcc, paths.patch_dir / 'gcc' / 'disable-default-utf8-manifest.patch')

    if ver.utf8_user_crt:
      # U8CRT: spec
      if v.major >= 17:
        patch(paths.src_dir.gcc, paths.patch_dir / 'gcc' / 'u8crt-spec-mcrtdll_17.patch')
      else:
        patch(paths.src_dir.gcc, paths.patch_dir / 'gcc' / 'u8crt-spec-mcrtdll_15.patch')
      patch(paths.src_dir.gcc, paths.patch_dir / 'gcc' / 'u8crt-spec-mutf8.patch')
      patch(paths.src_dir.gcc, paths.patch_dir / 'gcc' / 'u8crt-spec-stdlib.patch')
      patch(paths.src_dir.gcc, paths.patch_dir / 'gcc' / 'u8crt-build-libutf8-stdc++.patch')

      # U8CRT: validate UTF-8
      patch(paths.src_dir.gcc, paths.patch_dir / 'gcc' / 'u8crt-validate-utf8.patch')

    # Use Linux style tooldir
    # MinGW Lite install binutils with `tooldir=$prefix`, the common practice in Linux.
    # However, GCC tries to locate the tools in $prefix/$triplet and then falls back to PATH.
    # It will fail without PATH, or even worse, calls unexpected tools from other toolchain.
    # We adjust the strategy to make it work without PATH.
    patch(paths.src_dir.gcc, paths.patch_dir / 'gcc' / 'use-linux-style-tooldir.patch')

    # Use mingw32-make for LTO
    # parallel LTO may call incompatible, POSIX `make.exe`
    # https://github.com/redpanda-cpp/mingw-lite/issues/12
    patch(paths.src_dir.gcc, paths.patch_dir / 'gcc' / 'use-mingw32-make-for-lto.patch')

    # Pass CXXFLAGS_FOR_BUILD
    patch(paths.src_dir.gcc, paths.patch_dir / 'gcc' / 'pass-cxxflags-for-build.patch')

    # Fix decloned C4 constructor
    # error bootstrapping libstdc++ with Os/Oz:
    #   undefined reference basic_string::basic_string(basic_string &&) (C4 version)
    # exposed by https://gcc.gnu.org/r16-8510-g395e5cef29d
    # patch from https://gcc.gnu.org/pipermail/gcc-patches/2026-July/724676.html
    # see also https://github.com/skeeto/w64devkit/commit/3dc8d3da4441f6927ed8a57ee6e3cdaf480a0993
    patch(paths.src_dir.gcc, paths.patch_dir / 'gcc' / 'avoid-decloned-c4-constructor.patch')

    # Fix make variable
    # - gcc 12 use `override CFLAGS +=` to handle PGO build, which breaks workaround for ucrt `access`
    if v.major >= 14:
      patch(paths.src_dir.gcc, paths.patch_dir / 'gcc' / 'fix-make-variable_14.patch')
    else:
      patch(paths.src_dir.gcc, paths.patch_dir / 'gcc' / 'fix-make-variable_12.patch')

    # Allow missing shared libgcc
    patch(paths.src_dir.gcc, paths.patch_dir / 'gcc' / 'allow-missing-shared-libgcc.patch')

    # Fix pre-586 atomic link
    if ver.march in ('i386', 'i486'):
      if v.major >= 17:
        patch(paths.src_dir.gcc, paths.patch_dir / 'gcc' / 'fix-pre586-atomic-link_17.patch')
      elif v.major >= 14:
        patch(paths.src_dir.gcc, paths.patch_dir / 'gcc' / 'fix-pre586-atomic-link_14.patch')
      else:
        patch(paths.src_dir.gcc, paths.patch_dir / 'gcc' / 'fix-pre586-atomic-link_13.patch')

    # Migrate i386 sync builtin
    if ver.march == 'i386':
      patch(paths.src_dir.gcc, paths.patch_dir / 'gcc' / 'migrate-i386-sync-builtin.patch')

    # Skip CPUID availability check
    if ver.arch == '32':
      patch(paths.src_dir.gcc, paths.patch_dir / 'gcc' / 'skip-cpuid-availability-check.patch')

    # Allow UTF-8 module name
    if v.major < 17:
      patch(paths.src_dir.gcc, paths.patch_dir / 'gcc' / 'allow-utf8-module-name.patch')

    # Fix preprocessor encoding
    # - __FILE__ macro encoding
    # - #include directive encoding
    if not ver.utf8_thunk:
      patch(paths.src_dir.gcc, paths.patch_dir / 'gcc' / 'fix-pp-encoding.patch')

    # Fix VT sequence
    patch(paths.src_dir.gcc, paths.patch_dir / 'gcc' / 'fix-vt-seq.patch')

    # Fix libcpp setlocale
    # libcpp defines `setlocale` if `HAVE_SETLOCALE` not defined, but its configure.ac does not check `setlocale` at all
    patch(paths.src_dir.gcc, paths.patch_dir / 'gcc' / 'fix-libcpp-setlocale.patch')

    # Fix ostream::operator<< call frame
    # The function
    #   ostream &ostream::operator<<(ostream &(*func)(ostream &))
    #   {
    #     return func(*this);
    #   }
    # is a tail call, and can be optimized to
    #   jmp *rdx
    # But the missing call frame can fool the debugger, breaking its "step over" function.
    if v.major >= 15:
      patch(paths.src_dir.gcc, paths.patch_dir / 'gcc' / 'fix-ostream-left-shift-operator-call-frame_15.patch')
    else:
      patch(paths.src_dir.gcc, paths.patch_dir / 'gcc' / 'fix-ostream-left-shift-operator-call-frame_13.patch')

    # Fix _WIN32_WINNT protected declaration
    if v.major >= 16:
      patch(paths.src_dir.gcc, paths.patch_dir / 'gcc/fix-win32-winnt-protected-declaration.patch')

    # libstdc++: always enable symlink
    if v.major >= 17:
      patch(paths.src_dir.gcc, paths.patch_dir / 'gcc' / 'libstdc++-always-enable-symlink.patch')

    # Disable vectorized lexer
    if ver.min_os.major < 5:
      if v.major >= 15:
        patch(paths.src_dir.gcc, paths.patch_dir / 'gcc' / 'disable-vectorized-lexer_15.patch')
      else:
        patch(paths.src_dir.gcc, paths.patch_dir / 'gcc' / 'disable-vectorized-lexer_13.patch')

    # Parser-friendly diagnostics
    po_dir = paths.src_dir.gcc / 'gcc' / 'po'
    po_files = list(po_dir.glob('*.po'))
    subprocess.run([
      'sed',
      '-i', '-E',
      '/^msgid "(error|warning): "/,+1 d',
      *po_files
    ], check = True)

    patch_done(paths.src_dir.gcc)

def _gdb(ver: BranchProfile, paths: ProjectPaths, download_only: bool):
  urls = [
    f'https://ftpmirror.gnu.org/gnu/gdb/{paths.src_arx.gdb.name}',
    f'https://ftp.gnu.org/gnu/gdb/{paths.src_arx.gdb.name}',
  ]
  validate_and_download(paths.src_arx.gdb, urls)
  if download_only:
    return

  if check_and_extract(paths.src_dir.gdb, paths.src_arx.gdb):
    v = Version(ver.gdb)

    # Disable runtime linking -A/-W
    if ver.utf8_thunk:
      patch(paths.src_dir.gdb, paths.patch_dir / 'gdb' / 'disable-runtime-linking-aw.patch')

    # Fix path corruption
    if v.major >= 15:
      patch(paths.src_dir.gdb, paths.patch_dir / 'gdb' / 'fix-path-corruption_15.patch')
    else:
      # early implementation is so buggy that we simply ignore it
      # see below "Ingore long path"
      pass

    # Fix thread
    if v.major >= 16:
      patch(paths.src_dir.gdb, paths.patch_dir / 'gdb' / 'fix-thread_16.patch')
    else:
      patch(paths.src_dir.gdb, paths.patch_dir / 'gdb' / 'fix-thread_14.patch')

    # Fix iconv 'CP65001'
    patch(paths.src_dir.gdb, paths.patch_dir / 'gdb' / 'fix-iconv-cp65001.patch')

    # Fix pythondir
    if not ver.utf8_thunk:
      patch(paths.src_dir.gdb, paths.patch_dir / 'gdb' / 'fix-pythondir.patch')

    # Ignore long path
    if v.major >= 15:
      if ver.min_os.major < 4:
        patch(paths.src_dir.gdb, paths.patch_dir / 'gdb' / 'ignore-long-path_9x.patch')
    else:
      patch(paths.src_dir.gdb, paths.patch_dir / 'gdb' / 'ignore-long-path_buggy.patch')

    if ver.min_os.major < 4:
      # Fix 9x select
      patch(paths.src_dir.gdb, paths.patch_dir / 'gdb' / 'fix-9x-select.patch')

      # Fix 9x negative P/TID
      patch(paths.src_dir.gdb, paths.patch_dir / 'gdb' / 'fix-9x-negative-ptid.patch')

    patch_done(paths.src_dir.gdb)

def _gmp(ver: BranchProfile, paths: ProjectPaths, download_only: bool):
  urls = [
    f'https://ftpmirror.gnu.org/gnu/gmp/{paths.src_arx.gmp.name}',
    f'https://ftp.gnu.org/gnu/gmp/{paths.src_arx.gmp.name}',
  ]
  validate_and_download(paths.src_arx.gmp, urls)
  if download_only:
    return

  check_and_extract(paths.src_dir.gmp, paths.src_arx.gmp)
  patch_done(paths.src_dir.gmp)

def _iconv_gnu(ver: BranchProfile, paths: ProjectPaths, download_only: bool):
  urls = [
    f'https://ftpmirror.gnu.org/gnu/libiconv/{paths.src_arx.iconv.name}',
    f'https://ftp.gnu.org/gnu/libiconv/{paths.src_arx.iconv.name}',
  ]
  validate_and_download(paths.src_arx.iconv, urls)
  if download_only:
    return

  if check_and_extract(paths.src_dir.iconv, paths.src_arx.iconv):
    # Fix rc naming convention
    patch(paths.src_dir.iconv, paths.patch_dir / 'iconv' / 'fix-rc-naming-convention.patch')

    patch_done(paths.src_dir.iconv)

def _iconv_win32(ver: BranchProfile, paths: ProjectPaths):
  shutil.copytree(
    paths.in_tree_src_tree.iconv,
    paths.in_tree_src_dir.iconv,
    ignore = shutil.ignore_patterns(
      '.cache',
      '.vscode',
      '.xmake',
      'build',
      'pkg',
    ),
    dirs_exist_ok = True,
  )

def _intl(ver: BranchProfile, paths: ProjectPaths):
  shutil.copytree(
    paths.in_tree_src_tree.intl,
    paths.in_tree_src_dir.intl,
    ignore = shutil.ignore_patterns(
      '.cache',
      '.vscode',
      '.xmake',
      'build',
      'pkg',
      '*.mo',
    ),
    dirs_exist_ok = True,
  )

def _isl(ver: BranchProfile, paths: ProjectPaths, download_only: bool):
  url = f'https://libisl.sourceforge.io/{paths.src_arx.isl.name}'
  validate_and_download(paths.src_arx.isl, [url])
  if download_only:
    return

  check_and_extract(paths.src_dir.isl, paths.src_arx.isl)
  patch_done(paths.src_dir.isl)

def _make(ver: BranchProfile, paths: ProjectPaths, download_only: bool):
  urls = [
    f'https://ftpmirror.gnu.org/gnu/make/{paths.src_arx.make.name}',
    f'https://ftp.gnu.org/gnu/make/{paths.src_arx.make.name}',
  ]
  validate_and_download(paths.src_arx.make, urls)
  if download_only:
    return

  check_and_extract(paths.src_dir.make, paths.src_arx.make)
  patch_done(paths.src_dir.make)

def _mcfgthread(ver: BranchProfile, paths: ProjectPaths, download_only: bool):
  url = f'https://github.com/lhmouse/mcfgthread/archive/refs/tags/v{ver.mcfgthread}.tar.gz'
  validate_and_download(paths.src_arx.mcfgthread, [url])
  if download_only:
    return

  if check_and_extract(paths.src_dir.mcfgthread, paths.src_arx.mcfgthread):
    v = Version(ver.mcfgthread.replace('-ga', ''))

    # Fix bootstrap
    if v < Version('2.1'):
      patch(paths.src_dir.mcfgthread, paths.patch_dir / 'mcfgthread' / 'fix-bootstrap.patch')

    patch_done(paths.src_dir.mcfgthread)

def _meson(ver: BranchProfile, paths: ProjectPaths, download_only: bool):
  url = f'https://github.com/mesonbuild/meson/releases/download/{ver.meson}/{paths.src_arx.meson.name}'
  validate_and_download(paths.src_arx.meson, [url])
  if download_only:
    return

  check_and_extract(paths.src_dir.meson, paths.src_arx.meson)
  patch_done(paths.src_dir.meson)

def _mingw(ver: BranchProfile, paths: ProjectPaths, download_only: bool):
  url = f'https://downloads.sourceforge.net/project/mingw-w64/mingw-w64/mingw-w64-release/{paths.src_arx.mingw.name}'
  validate_and_download(paths.src_arx.mingw, [url])
  if download_only:
    return

  if check_and_extract(paths.src_dir.mingw, paths.src_arx.mingw):
    v = Version(ver.mingw)

    # CRT: Fix def typo
    if v.major >= 14:
      patch(paths.src_dir.mingw, paths.patch_dir / 'crt' / 'fix-def-typo.patch')

    # CRT: Fix import module name
    if v.major >= 12:
      patch(paths.src_dir.mingw, paths.patch_dir / 'crt' / 'fix-import-module-name_12.patch')
    else:
      patch(paths.src_dir.mingw, paths.patch_dir / 'crt' / 'fix-import-module-name_11.patch')

    # CRT: Fix emu
    if v.major >= 13:
      pass
    elif v.major >= 12:
      patch(paths.src_dir.mingw, paths.patch_dir / 'crt' / 'fix-emu_12.patch')
    else:
      patch(paths.src_dir.mingw, paths.patch_dir / 'crt' / 'fix-emu_11.patch')

    # CRT: Fix SSP guard type
    if v.major < 15:
      patch(paths.src_dir.mingw, paths.patch_dir / 'crt' / 'fix-ssp-guard-type.patch')

    # CRT and winpthreads: migrate i386 sync builtin
    if ver.march == 'i386':
      if v.major >= 13:
        patch(paths.src_dir.mingw, paths.patch_dir / 'crt' / 'migrate-i386-sync-builtin_13.patch')
      else:
        patch(paths.src_dir.mingw, paths.patch_dir / 'crt' / 'migrate-i386-sync-builtin_11.patch')

      if v.major < 12:
        patch(paths.src_dir.mingw, paths.patch_dir / 'winpthreads' / 'migrate-i386-sync-builtin.patch')

    # Winpthreads: Fix linkage
    if v.major == 13:
      patch(paths.src_dir.mingw, paths.patch_dir / 'winpthreads' / 'fix-linkage.patch')

    patch_done(paths.src_dir.mingw)

def _mpc(ver: BranchProfile, paths: ProjectPaths, download_only: bool):
  urls = [
    f'https://ftpmirror.gnu.org/gnu/mpc/{paths.src_arx.mpc.name}',
    f'https://ftp.gnu.org/gnu/mpc/{paths.src_arx.mpc.name}',
  ]
  validate_and_download(paths.src_arx.mpc, urls)
  if download_only:
    return

  check_and_extract(paths.src_dir.mpc, paths.src_arx.mpc)
  patch_done(paths.src_dir.mpc)

def _mpfr(ver: BranchProfile, paths: ProjectPaths, download_only: bool):
  urls = [
    f'https://ftpmirror.gnu.org/gnu/mpfr/{paths.src_arx.mpfr.name}',
    f'https://ftp.gnu.org/gnu/mpfr/{paths.src_arx.mpfr.name}',
  ]
  validate_and_download(paths.src_arx.mpfr, urls)
  if download_only:
    return

  check_and_extract(paths.src_dir.mpfr, paths.src_arx.mpfr)
  patch_done(paths.src_dir.mpfr)

def _nowide(ver: BranchProfile, paths: ProjectPaths, download_only: bool):
  url = f'https://github.com/boostorg/nowide/releases/download/v{ver.nowide}/{paths.src_arx.nowide.name}'
  validate_and_download(paths.src_arx.nowide, [url])
  if download_only:
    return

  check_and_extract(paths.src_dir.nowide, paths.src_arx.nowide)
  patch_done(paths.src_dir.nowide)

def _pdcurses(ver: BranchProfile, paths: ProjectPaths, download_only: bool):
  url = f'https://github.com/wmcbrine/PDCurses/archive/refs/tags/{ver.pdcurses}.tar.gz'
  validate_and_download(paths.src_arx.pdcurses, [url])
  if download_only:
    return

  check_and_extract(paths.src_dir.pdcurses, paths.src_arx.pdcurses)
  patch_done(paths.src_dir.pdcurses)

def _pkgconf(ver: BranchProfile, paths: ProjectPaths, download_only: bool):
  v = Version(ver.pkgconf)

  if v >= Version('3.0'):
    url = f'https://github.com/pkgconf/pkgconf/releases/download/pkgconf-{ver.pkgconf}/{paths.src_arx.pkgconf.name}'
  else:
    url = f'https://github.com/pkgconf/pkgconf/archive/refs/tags/pkgconf-{ver.pkgconf}.tar.gz'

  validate_and_download(paths.src_arx.pkgconf, [url])
  if download_only:
    return

  if check_and_extract(paths.src_dir.pkgconf, paths.src_arx.pkgconf):
    # Build for static toolchain
    if v >= Version('3.0'):
      patch(paths.src_dir.pkgconf, paths.patch_dir / 'pkgconf/static-toolchain_3.0.patch')
    elif v >= Version('2.5'):
      patch(paths.src_dir.pkgconf, paths.patch_dir / 'pkgconf/static-toolchain_2.5.patch')
    else:
      patch(paths.src_dir.pkgconf, paths.patch_dir / 'pkgconf/static-toolchain_2.1.patch')

    patch_done(paths.src_dir.pkgconf)

def _python(ver: BranchProfile, paths: ProjectPaths, download_only: bool):
  url = f'https://www.python.org/ftp/python/{ver.python}/{paths.src_arx.python.name}'
  validate_and_download(paths.src_arx.python, [url])
  if download_only:
    return

  if check_and_extract(paths.src_dir.python, paths.src_arx.python):
    v = Version(ver.python)

    # Fix thread touch last error
    # https://github.com/python/cpython/pull/104531
    if v >= Version('3.12') and v < Version('3.13'):
      patch(paths.src_dir.python, paths.patch_dir / 'python/fix-thread-touch-last-error_3.12.patch')

    # Alternative build system
    if v >= Version('3.14'):
      shutil.copy(paths.patch_dir / 'python/xmake_3.14.lua', paths.src_dir.python / 'xmake.lua')
      patch(paths.src_dir.python, paths.patch_dir / 'python/fix-mingw-build_3.14.patch')
    elif v >= Version('3.13'):
      shutil.copy(paths.patch_dir / 'python/xmake_3.13.lua', paths.src_dir.python / 'xmake.lua')
      patch(paths.src_dir.python, paths.patch_dir / 'python/fix-mingw-build_3.13.patch')
    else:
      shutil.copy(paths.patch_dir / 'python/xmake_3.12.lua', paths.src_dir.python / 'xmake.lua')
      patch(paths.src_dir.python, paths.patch_dir / 'python/fix-mingw-build_3.12.patch')
    shutil.copy(paths.patch_dir / 'python/python-config.sh', paths.src_dir.python / 'python-config.sh')

    # Fix CPUID use
    if v >= Version('3.13'):
      patch(paths.src_dir.python, paths.patch_dir / 'python/mimalloc-cpuid-check.patch')

    patch_done(paths.src_dir.python)

def _setuptools(ver: BranchProfile, paths: ProjectPaths, download_only: bool):
  url = f'https://github.com/pypa/setuptools/archive/refs/tags/v{ver.setuptools}.tar.gz'
  validate_and_download(paths.src_arx.setuptools, [url])
  if download_only:
    return

  check_and_extract(paths.src_dir.setuptools, paths.src_arx.setuptools)
  patch_done(paths.src_dir.setuptools)

def _thunk(ver: BranchProfile, paths: ProjectPaths):
  shutil.copytree(
    paths.in_tree_src_tree.thunk,
    paths.in_tree_src_dir.thunk,
    ignore = shutil.ignore_patterns(
      '.cache',
      '.vscode',
      '.xmake',
      'build',
    ),
    dirs_exist_ok = True,
  )

def _xmake(ver: BranchProfile, paths: ProjectPaths, download_only: bool):
  release_name = paths.src_arx.xmake.name.replace('xmake-', 'xmake-v')
  url = f'https://github.com/xmake-io/xmake/releases/download/v{ver.xmake}/{release_name}'
  validate_and_download(paths.src_arx.xmake, [url])
  if download_only:
    return

  if check_and_extract(paths.src_dir.xmake, paths.src_arx.xmake):
    tbox = paths.src_dir.xmake / 'core/src/tbox/tbox'

    # disable werror
    xmake_lua = paths.src_dir.xmake / 'core/xmake.lua'
    with open(xmake_lua, 'r') as f:
      xmake_lua_content = f.readlines()
    with open(xmake_lua, 'w') as f:
      for line in xmake_lua_content:
        if line.startswith('set_warnings'):
          f.write('set_warnings("all")\n')
        else:
          f.write(line)

    # DOS capital path
    patch(paths.src_dir.xmake, paths.patch_dir / 'xmake/DOS-CAPITAL-PATH.patch')

    # Fix MinGW link
    patch(paths.src_dir.xmake, paths.patch_dir / 'xmake/fix-mingw-link.patch')

    # Tbox: ignore process group
    patch(tbox, paths.patch_dir / 'xmake/tbox-ignore-process-group.patch')

    # Tbox: reduce runtime linking
    patch(tbox, paths.patch_dir / 'xmake/tbox-reduce-runtime-linking.patch')

    # Tbox: fix 9x file time range
    patch(tbox, paths.patch_dir / 'xmake/tbox-fix-9x-file-time-range.patch')

    # Tbox: 9x IOCP fallback
    patch(tbox, paths.patch_dir / 'xmake/tbox-9x-iocp-fallback.patch')

    patch_done(paths.src_dir.xmake)

def _zlib_net(ver: BranchProfile, paths: ProjectPaths, download_only: bool):
  url = f'https://github.com/madler/zlib/releases/download/v{ver.zlib_net}/{paths.src_arx.zlib_net.name}'
  validate_and_download(paths.src_arx.zlib_net, [url])
  if download_only:
    return

  check_and_extract(paths.src_dir.zlib_net, paths.src_arx.zlib_net)
  patch_done(paths.src_dir.zlib_net)

def _zstd(ver: BranchProfile, paths: ProjectPaths, download_only: bool):
  url = f'https://github.com/facebook/zstd/releases/download/v{ver.zstd}/{paths.src_arx.zstd.name}'
  validate_and_download(paths.src_arx.zstd, [url])
  if download_only:
    return

  check_and_extract(paths.src_dir.zstd, paths.src_arx.zstd)
  patch_done(paths.src_dir.zstd)

def prepare_source(ver: BranchProfile, paths: ProjectPaths, download_only: bool):
  _binutils(ver, paths, download_only)
  _expat(ver, paths, download_only)
  _gcc(ver, paths, download_only)
  _gdb(ver, paths, download_only)
  _gmp(ver, paths, download_only)
  if ver.iconv_win32:
    if not download_only:
      _iconv_win32(ver, paths)
  else:
    _iconv_gnu(ver, paths, download_only)
  _intl(ver, paths)
  _isl(ver, paths, download_only)
  _make(ver, paths, download_only)
  _mcfgthread(ver, paths, download_only)
  _meson(ver, paths, download_only)
  _mingw(ver, paths, download_only)
  _mpc(ver, paths, download_only)
  _mpfr(ver, paths, download_only)
  _nowide(ver, paths, download_only)
  _pdcurses(ver, paths, download_only)
  _pkgconf(ver, paths, download_only)
  _python(ver, paths, download_only)
  _setuptools(ver, paths, download_only)
  _thunk(ver, paths)
  _xmake(ver, paths, download_only)
  _zlib_net(ver, paths, download_only)
  _zstd(ver, paths, download_only)
