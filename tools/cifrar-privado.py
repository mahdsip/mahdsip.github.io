#!/usr/bin/env python3
"""Cifra las páginas privadas del blog (viajes y familia) con StatiCrypt.

Los borradores sin cifrar, sus fotos y la contraseña viven FUERA del repositorio,
en la carpeta privada (por defecto ~/.config/myagent-homelab/blog-privado):

    blog-privado/
        password                  contraseña, una línea (permisos 600)
        .staticrypt.json          salt de StatiCrypt (se crea la primera vez)
        src/vida/viajes/*.html    páginas sin cifrar
        src/vida/viajes/img/*     fotos de esas páginas
        src/vida/familia/...      ídem para la familia

El script:
  1. mete cada foto local referenciada con <img src="img/..."> dentro de la página
     (redimensionada a 1600 px y SIN metadatos: se pierde el GPS de las fotos del móvil),
  2. cifra las páginas con StatiCrypt (AES-256, clave derivada con PBKDF2),
  3. escribe en el repositorio solo el resultado cifrado, con la misma ruta.

Uso:
    python3 tools/cifrar-privado.py            # cifra todo
    python3 tools/cifrar-privado.py --check    # solo comprueba que no hay texto en claro en el repo

Requisitos: Python 3 con Pillow y Node.js (usa `npx staticrypt@3`).
"""
import argparse
import base64
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageOps

REPO = Path(__file__).resolve().parent.parent
PRIVATE = Path(os.environ.get('BLOG_PRIVADO', '~/.config/myagent-homelab/blog-privado')).expanduser()
SRC = PRIVATE / 'src'
MARKER = 'BLOG-PRIVADO-SIN-CIFRAR'   # cada borrador lo lleva en un comentario; nunca debe llegar al repo
MAX_SIDE = 1600

TEMPLATE = {
    '--template-title': 'Zona privada - Blog de Miguel Angel Huerta',
    '--template-instructions': 'Esta página es privada. Introduce la contraseña de la familia.',
    '--template-placeholder': 'Contraseña',
    '--template-button': 'Entrar',
    '--template-remember': 'Recordarme en este dispositivo',
    '--template-error': 'Contraseña incorrecta',
    '--template-toggle-show': 'Mostrar contraseña',
    '--template-toggle-hide': 'Ocultar contraseña',
    '--template-color-primary': '#1d1d1d',
    '--template-color-secondary': '#f2f2f2',
}


def inline_images(html: str, base: Path) -> str:
    def repl(m):
        src = m.group(2)
        if re.match(r'(https?:|data:|/|\.\./)', src):
            return m.group(0)
        path = (base / src).resolve()
        if not path.is_file():
            sys.exit(f'Falta la imagen {path}')
        im = ImageOps.exif_transpose(Image.open(path)).convert('RGB')
        im.thumbnail((MAX_SIDE, MAX_SIDE), Image.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, 'JPEG', quality=80, optimize=True, progressive=True)   # sin exif: no se copian metadatos
        data = base64.b64encode(buf.getvalue()).decode()
        return f'{m.group(1)}data:image/jpeg;base64,{data}{m.group(3)}'
    return re.sub(r'(<img\b[^>]*?\bsrc=")([^"]+)(")', repl, html)


def check_repo() -> bool:
    bad = []
    for p in REPO.rglob('*.html'):
        if '.git' in p.parts:
            continue
        if MARKER in p.read_text(encoding='utf-8', errors='ignore'):
            bad.append(p.relative_to(REPO))
    if bad:
        print('ERROR: páginas privadas SIN CIFRAR en el repositorio:', *bad, sep='\n  ')
        return False
    print('OK: no hay páginas privadas sin cifrar en el repositorio')
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--check', action='store_true')
    args = ap.parse_args()
    if args.check:
        sys.exit(0 if check_repo() else 1)

    pw_file = PRIVATE / 'password'
    if not pw_file.is_file():
        sys.exit(f'No existe {pw_file}')
    if pw_file.stat().st_mode & 0o077:
        sys.exit(f'{pw_file} no debe ser legible por otros usuarios (chmod 600)')
    password = pw_file.read_text(encoding='utf-8').strip()
    pages = sorted(SRC.rglob('*.html'))
    if not pages:
        sys.exit(f'No hay páginas en {SRC}')

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        os.chmod(tmp, 0o700)
        staged = tmp / 'in'
        for page in pages:
            rel = page.relative_to(SRC)
            html = page.read_text(encoding='utf-8')
            if MARKER not in html:
                sys.exit(f'{rel} no lleva el comentario {MARKER}; añádelo para poder verificar el cifrado')
            out = staged / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(inline_images(html, page.parent), encoding='utf-8')

        options = ['--config', '.staticrypt.json', '--remember', '30', '--short']
        for k, v in TEMPLATE.items():
            options += [k, v]
        env = dict(os.environ, STATICRYPT_PASSWORD=password)
        # staticrypt aplana las rutas: se cifra página a página para conservar la estructura.
        # Se ejecuta desde la carpeta privada porque solo acepta una ruta relativa para --config,
        # y así el salt (.staticrypt.json) se guarda junto a la contraseña.
        for page in sorted(staged.rglob('*.html')):
            rel = page.relative_to(staged)
            outdir = tmp / 'out' / rel.parent
            cmd = ['npx', '-y', 'staticrypt@3', str(page), '-d', str(outdir), *options]
            subprocess.run(cmd, check=True, env=env, cwd=PRIVATE, stdout=subprocess.DEVNULL)
            enc = (outdir / page.name).read_text(encoding='utf-8')
            if MARKER in enc or 'staticrypt' not in enc.lower():
                sys.exit(f'El resultado de {rel} no parece cifrado; no se copia nada')
            dest = REPO / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(outdir / page.name, dest)
            print(f'cifrada {rel}  ({dest.stat().st_size // 1024} KB)')

    if not check_repo():
        sys.exit(1)


if __name__ == '__main__':
    main()
