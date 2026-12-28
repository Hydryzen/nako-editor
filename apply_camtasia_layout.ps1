# apply_camtasia_layout.ps1  (v1 + escalado 1080p)
# Uso:
#   .\apply_camtasia_layout.ps1            -> aplica cambios (con backup)
#   .\apply_camtasia_layout.ps1 -Rollback  -> restaura el último backup
param(
    [switch]$Rollback
)

$ErrorActionPreference = "Stop"
$root = (Get-Location).Path
$uiPy = Join-Path $root "ui\ui.py"
$stylesQss = Join-Path $root "ui\styles.qss"
$backupDir = Join-Path $root "backups\camtasia_layout"

function New-Backup {
    if (-not (Test-Path $backupDir)) { New-Item -ItemType Directory -Path $backupDir | Out-Null }
    $ts = Get-Date -Format "yyyyMMdd-HHmmss"
    $dst = Join-Path $backupDir $ts
    New-Item -ItemType Directory -Path $dst | Out-Null
    Copy-Item $uiPy      (Join-Path $dst "ui.py")     -Force
    Copy-Item $stylesQss (Join-Path $dst "styles.qss") -Force
    Set-Content -Path (Join-Path $backupDir "LATEST.txt") -Value $ts -Encoding utf8
    Write-Host "[backup] $dst"
    return $dst
}

function Get-LatestBackup {
    $latestFile = Join-Path $backupDir "LATEST.txt"
    if (-not (Test-Path $latestFile)) { throw "No hay backup previo en $backupDir" }
    $ts = (Get-Content $latestFile -Raw).Trim()
    return Join-Path $backupDir $ts
}

if ($Rollback) {
    $dst = Get-LatestBackup
    Copy-Item (Join-Path $dst "ui.py")      $uiPy      -Force
    Copy-Item (Join-Path $dst "styles.qss") $stylesQss -Force
    Write-Host "[rollback] restaurado desde $dst"
    exit 0
}

# ---------- Backup ----------
$backupPath = New-Backup

# ---------- 1) ui/ui.py : reemplazar métodos ----------
$src = Get-Content $uiPy -Raw -Encoding utf8

function Replace-Method {
    param(
        [string]$Text,
        [string]$MethodName,
        [string]$NewBody
    )
    $pattern = "(?ms)^    def " + [regex]::Escape($MethodName) + "\(.*?(?=^    def |\z)"
    if (-not [regex]::IsMatch($Text, $pattern)) {
        throw "No se encontró el método $MethodName en ui.py"
    }
    return [regex]::Replace($Text, $pattern, $NewBody.TrimEnd() + "`r`n`r`n", 1)
}

# --- build: igual que v1, pero con tamaño/posición adaptados a la pantalla ---
$newBuild = @'
    def build(self):
        window = self.window
        window.setWindowTitle('Nako Editor')

        # --- Escalado a la pantalla real (1080p con barra de tareas ~1920x1040) ---
        screen = QApplication.primaryScreen()
        avail = screen.availableGeometry() if screen else None
        if avail is not None:
            w = min(1600, max(1100, avail.width() - 80))
            h = min(960,  max(700,  avail.height() - 80))
        else:
            w, h = 1450, 900
        window.resize(w, h)
        if avail is not None:
            window.move(
                avail.x() + max(0, (avail.width() - w) // 2),
                avail.y() + max(0, (avail.height() - h) // 2),
            )

        window.setStyleSheet(self._load_stylesheet())

        central = QWidget()
        window.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # 1) Top bar
        root.addWidget(self._build_top_bar())

        # 2) Body: rail + drawer + stage (sin timeline)
        body = QWidget()
        body_layout = QHBoxLayout(body)
        self.body_layout = body_layout
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(0)

        body_layout.addWidget(self._build_rail())
        body_layout.addWidget(self._build_drawer())

        center_wrap = self._build_center_area()
        self.center_wrap = center_wrap
        body_layout.addWidget(center_wrap, 1)

        # 3) Timeline a ancho completo
        tl_wrap = QWidget()
        tl_wrap_layout = QVBoxLayout(tl_wrap)
        tl_wrap_layout.setContentsMargins(0, 0, 0, 0)
        tl_wrap_layout.setSpacing(0)
        tl_wrap_layout.addWidget(self._build_timeline_container(), 1)
        self.timeline_full_wrap = tl_wrap

        from PySide6.QtWidgets import QSplitter
        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.setObjectName("mainSplitter")
        splitter.setChildrenCollapsible(False)
        splitter.addWidget(body)
        splitter.addWidget(tl_wrap)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        # Reparto proporcional al alto útil real (descontando top bar)
        usable = max(400, h - 48)
        splitter.setSizes([int(usable * 0.60), int(usable * 0.40)])
        self.main_splitter = splitter
        root.addWidget(splitter, 1)

        if "media" in self.rail_buttons:
            self.rail_buttons["media"].setChecked(True)
            self.select_rail("media")
'@

$newCenter = @'
    def _build_center_area(self):
        wrap = QWidget()
        wrap.setObjectName("centerArea")
        layout = QVBoxLayout(wrap)
        self.center_layout = layout
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(10)
        layout.addWidget(self._build_stage(), 1)
        return wrap
'@

$newTopBar = @'
    def _build_top_bar(self):
        top_bar = QFrame()
        top_bar.setObjectName('topBar')
        top_bar.setFixedHeight(44)
        layout = QHBoxLayout(top_bar)
        layout.setContentsMargins(12, 4, 12, 4)
        layout.setSpacing(8)

        lbl = QLabel('Nako Editor')
        lbl.setObjectName("editorTitle")
        layout.addWidget(lbl)

        layout.addSpacing(18)
        layout.addWidget(self._btn('Guardar', click=self.window.save_project))
        layout.addWidget(self._btn('Abrir', click=self.window.load_project))
        layout.addWidget(self._btn('Exportar', 'exportBtn', self.window.export_video))
        layout.addStretch()
        return top_bar
'@

$newFinish = @'
    def finish_timeline(self):
        if getattr(self, "_right_rail_added", False):
            return
        right_rail = QFrame()
        right_rail.setObjectName("rightRail")
        right_rail.setFixedWidth(56)
        rr_layout = QVBoxLayout(right_rail)
        rr_layout.setContentsMargins(4, 12, 4, 12)
        sub_lbl = QLabel("CC\nSubtítulos")
        sub_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sub_lbl.setObjectName("subtitleLabel")
        rr_layout.addWidget(sub_lbl)
        rr_layout.addStretch()
        self.body_layout.addWidget(right_rail)
        self._right_rail_added = True
'@

$src = Replace-Method -Text $src -MethodName "build"               -NewBody $newBuild
$src = Replace-Method -Text $src -MethodName "_build_center_area"  -NewBody $newCenter
$src = Replace-Method -Text $src -MethodName "_build_top_bar"      -NewBody $newTopBar
$src = Replace-Method -Text $src -MethodName "finish_timeline"     -NewBody $newFinish

Set-Content -Path $uiPy -Value $src -Encoding utf8
Write-Host "[ok] ui/ui.py actualizado"

# ---------- 2) ui/styles.qss : solo estilos estructurales ----------
$extra = @'

/* =========================================
   Estructura Camtasia (sin cambiar paleta)
   ========================================= */
QWidget#centerArea {
    background: transparent;
}

QSplitter#mainSplitter::handle {
    background: #303A42;
    height: 3px;
}
QSplitter#mainSplitter::handle:hover {
    background: #00A8B8;
}
'@

$qss = Get-Content $stylesQss -Raw -Encoding utf8
if ($qss -notmatch "mainSplitter") {
    Add-Content -Path $stylesQss -Value $extra -Encoding utf8
    Write-Host "[ok] ui/styles.qss actualizado (solo estilos estructurales)"
} else {
    Write-Host "[skip] ui/styles.qss ya contiene mainSplitter"
}

Write-Host ""
Write-Host "Listo. Si algo falla, ejecuta:"
Write-Host "  .\apply_camtasia_layout.ps1 -Rollback"
Write-Host "Backup guardado en: $backupPath"