# -*- mode: python ; coding: utf-8 -*-
datas = [
    ('vendor/tesseract', 'tesseract'),
    ('app_logo.jpg', '.'),
]

a = Analysis(
    ['batch_replace_images.py'],
    pathex=[], binaries=[], datas=datas, hiddenimports=[], hookspath=[],
    hooksconfig={}, runtime_hooks=[],
    excludes=['pandas', 'scipy', 'numba', 'sqlalchemy', 'lxml', 'matplotlib',
              'sklearn', 'skimage', 'cv2', 'torch', 'tensorflow',
              'onnxruntime', 'rapidocr_onnxruntime', 'rembg', 'pymatting',
              'IPython', 'jupyter', 'notebook', 'PyQt5', 'PyQt6', 'PySide2',
              'PySide6', 'numexpr', 'tables', 'llvmlite', 'openpyxl'],
    noarchive=False, optimize=0,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, a.binaries, a.datas,
    name='拯救大专课堂作业计划', icon='app_logo.ico',
    debug=False, bootloader_ignore_signals=False, strip=False, upx=True,
    console=False, disable_windowed_traceback=False, argv_emulation=False,
    target_arch=None, codesign_identity=None, entitlements_file=None,
)
