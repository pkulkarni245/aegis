#!/usr/bin/env python3
"""
Deterministic generator for publication-grade vector (SVG) and raster (PNG) figures
for the research manuscript:
"Preventing Privacy Drift in Incremental Analytical Storage via Dual-Stage Spatial-Trie Admission Control"

Palette rules:
- Minimal plain white background (#FFFFFF)
- Primary ink: #111827 (charcoal/black)
- Secondary ink: #374151 (dark slate)
- Muted structural lines/fills: #E5E7EB, #F3F4F6, #F9FAFB, #9CA3AF
- Academic accent 1 (Primary data series / Safe path): #1E3A8A (deep navy)
- Academic accent 2 (Secondary series / Quarantine path): #4B5563 (slate gray)
- Academic accent 3 (Violation / Threshold / Fault marker): #991B1B (muted crimson)
"""

from __future__ import annotations

import math
import os
import re
import subprocess
from pathlib import Path

OUT_DIR = Path("/home/pavan/privacy_drift/paper/figures")
OUT_DIR.mkdir(parents=True, exist_ok=True)

COMMON_STYLE = """
  <defs>
    <marker id="arrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
      <path d="M 0 1.5 L 8 5 L 0 8.5 z" fill="#111827"/>
    </marker>
    <marker id="arrow-navy" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
      <path d="M 0 1.5 L 8 5 L 0 8.5 z" fill="#1E3A8A"/>
    </marker>
    <marker id="arrow-crimson" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
      <path d="M 0 1.5 L 8 5 L 0 8.5 z" fill="#991B1B"/>
    </marker>
  </defs>
  <style>
    text {
      font-family: 'Liberation Serif', 'Times New Roman', Times, Georgia, serif;
      fill: #111827;
    }
    .sans {
      font-family: 'Liberation Sans', 'Helvetica Neue', Arial, sans-serif;
    }
    .mono {
      font-family: 'Liberation Mono', 'Courier New', monospace;
    }
    .title {
      font-size: 14.5px;
      font-weight: bold;
      fill: #111827;
    }
    .subtitle {
      font-size: 12.5px;
      font-weight: bold;
      fill: #111827;
    }
    .label {
      font-size: 11px;
      fill: #111827;
    }
    .small {
      font-size: 10px;
      fill: #374151;
    }
    .caption {
      font-size: 9.5px;
      fill: #4B5563;
    }
    .box {
      fill: #FFFFFF;
      stroke: #111827;
      stroke-width: 1.2;
    }
    .box-accent {
      fill: #F3F4F6;
      stroke: #1E3A8A;
      stroke-width: 1.4;
    }
    .box-warn {
      fill: #FEF2F2;
      stroke: #991B1B;
      stroke-width: 1.3;
    }
    .box-muted {
      fill: #F9FAFB;
      stroke: #9CA3AF;
      stroke-width: 1;
    }
    .line-solid {
      stroke: #111827;
      stroke-width: 1.2;
      fill: none;
    }
    .line-navy {
      stroke: #1E3A8A;
      stroke-width: 1.6;
      fill: none;
    }
    .line-crimson {
      stroke: #991B1B;
      stroke-width: 1.6;
      fill: none;
    }
    .axis {
      stroke: #111827;
      stroke-width: 1;
      fill: none;
    }
    .grid {
      stroke: #E5E7EB;
      stroke-width: 1;
      stroke-dasharray: 3,3;
      fill: none;
    }
  </style>
"""


def make_fig1() -> str:
    """Figure 1: Aggregation Barrier vs. Microdata Admission Control & Privacy Drift Modes."""
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 405" width="960" height="405">
  <rect width="960" height="405" fill="#FFFFFF"/>
  {COMMON_STYLE}

  <!-- Panel A Frame -->
  <rect x="18" y="16" width="448" height="372" fill="#FFFFFF" stroke="#D1D5DB" stroke-width="1"/>
  <text x="242" y="38" text-anchor="middle" class="subtitle">(a) Statistical Query Regime (Protected by Aggregation Barrier)</text>

  <!-- Panel A Content -->
  <rect x="36" y="64" width="116" height="78" class="box-muted"/>
  <text x="94" y="90" text-anchor="middle" class="label" font-weight="bold">Raw Event Store</text>
  <text x="94" y="108" text-anchor="middle" class="small">Locked Internal Table</text>
  <text x="94" y="124" text-anchor="middle" class="caption">(Direct rows unexposed)</text>

  <line x1="152" y1="103" x2="188" y2="103" class="line-solid" marker-end="url(#arrow)"/>

  <rect x="190" y="56" width="132" height="94" class="box"/>
  <text x="256" y="80" text-anchor="middle" class="label" font-weight="bold">Sketch / DP Engine</text>
  <text x="256" y="98" text-anchor="middle" class="small">HLL++ / Theta / Laplace</text>
  <text x="256" y="116" text-anchor="middle" class="mono caption">N_hat = N + eps</text>
  <text x="256" y="134" text-anchor="middle" class="caption">Threshold: N_hat &gt;= 50</text>

  <!-- Aggregation Barrier Line -->
  <line x1="344" y1="50" x2="344" y2="181" stroke="#1E3A8A" stroke-width="2.2" stroke-dasharray="6,3"/>
  <text x="344" y="198" text-anchor="middle" class="small" font-weight="bold" fill="#1E3A8A">AGGREGATION BARRIER</text>
  <text x="344" y="212" text-anchor="middle" class="caption">(Blocks row-level linkage)</text>

  <line x1="322" y1="103" x2="364" y2="103" class="line-solid" marker-end="url(#arrow)"/>

  <rect x="366" y="64" width="84" height="78" class="box-accent"/>
  <text x="408" y="90" text-anchor="middle" class="label" font-weight="bold">Scalar Out</text>
  <text x="408" y="108" text-anchor="middle" class="mono caption">"Count: 51"</text>
  <text x="408" y="124" text-anchor="middle" class="caption">Summary only</text>

  <!-- Panel A Analysis Box -->
  <rect x="36" y="232" width="414" height="138" class="box-muted"/>
  <text x="48" y="254" class="label" font-weight="bold">Error Absorption Property (e.g., Google Analytics 4):</text>
  <text x="48" y="274" class="small">1. Suppose true cohort size is c = 47 (&lt; k = 50), and sketch noise yields N_hat = 51.</text>
  <text x="48" y="292" class="small">2. The consumer observes only the scalar integer "51" on an aggregate dashboard.</text>
  <text x="48" y="310" class="small">3. Underlying quasi-identifier tuples (ZIP, birth date, sex) never cross</text>
  <text x="60" y="326" class="small">the barrier; external voter-roll linkage is structurally impossible.</text>
  <text x="48" y="350" class="small" font-weight="bold">Result: Sketch estimation variance (+/- sigma) does not expose individual records.</text>

  <!-- Panel B Frame -->
  <rect x="484" y="16" width="458" height="372" fill="#FFFFFF" stroke="#D1D5DB" stroke-width="1"/>
  <text x="713" y="38" text-anchor="middle" class="subtitle">(b) Disaggregated Lakehouse Microdata Regime (No Aggregation Barrier)</text>

  <!-- Panel B: Two Distinct Drift Paths -->
  <!-- Vector 1: Append Drift -->
  <rect x="498" y="56" width="160" height="58" class="box"/>
  <text x="578" y="77" text-anchor="middle" class="label" font-weight="bold">Micro-Batch Append</text>
  <text x="578" y="93" text-anchor="middle" class="mono caption">+Delta: novel t* (c_new = 1)</text>
  <text x="578" y="107" text-anchor="middle" class="caption">c_hist(t*) = 0 &lt; k</text>

  <line x1="658" y1="85" x2="692" y2="85" class="line-crimson" marker-end="url(#arrow-crimson)"/>

  <rect x="694" y="56" width="144" height="58" class="box-warn"/>
  <text x="766" y="77" text-anchor="middle" class="label" font-weight="bold" fill="#991B1B">Admission Drift</text>
  <text x="766" y="93" text-anchor="middle" class="mono caption" fill="#991B1B">c_(W+1)(t*) = 1 &lt; k</text>
  <text x="766" y="107" text-anchor="middle" class="caption" fill="#991B1B">Unpeered Singleton in Parquet</text>

  <!-- Vector 2: Retraction Erosion -->
  <rect x="498" y="126" width="160" height="58" class="box"/>
  <text x="578" y="147" text-anchor="middle" class="label" font-weight="bold">Record Erasure</text>
  <text x="578" y="163" text-anchor="middle" class="mono caption">-Delta: delete 1 from t</text>
  <text x="578" y="177" text-anchor="middle" class="caption">c_hist(t) = k</text>

  <line x1="658" y1="155" x2="692" y2="155" class="line-crimson" marker-end="url(#arrow-crimson)"/>

  <rect x="694" y="126" width="144" height="58" class="box-warn"/>
  <text x="766" y="147" text-anchor="middle" class="label" font-weight="bold" fill="#991B1B">Retraction Erosion</text>
  <text x="766" y="163" text-anchor="middle" class="mono caption" fill="#991B1B">c_(W+1)(t) = k - 1 &lt; k</text>
  <text x="766" y="177" text-anchor="middle" class="caption" fill="#991B1B">Exposes remaining k-1 peers</text>

  <!-- Downstream Linkage -->
  <line x1="838" y1="85" x2="864" y2="120" class="line-crimson" marker-end="url(#arrow-crimson)"/>
  <line x1="838" y1="155" x2="864" y2="120" class="line-crimson" marker-end="url(#arrow-crimson)"/>

  <rect x="866" y="72" width="70" height="96" class="box"/>
  <text x="901" y="96" text-anchor="middle" class="label" font-weight="bold">SQL / ML</text>
  <text x="901" y="113" text-anchor="middle" class="small">&amp; Linkage</text>
  <text x="901" y="132" text-anchor="middle" class="caption">Direct Joins with</text>
  <text x="901" y="146" text-anchor="middle" class="caption">Voter Rolls</text>

  <!-- Panel B Analysis Box -->
  <rect x="498" y="200" width="430" height="170" class="box-muted"/>
  <text x="510" y="222" class="label" font-weight="bold">Two Vectors of Privacy Drift in Incremental Storage:</text>
  <text x="510" y="242" class="small"><tspan font-weight="bold">1. Admission Drift (Append):</tspan> Historical table D_W satisfies c_hist(t) &gt;= k.</text>
  <text x="522" y="259" class="small">Micro-batch appends novel tuple t* = (Age 88, Female, 02138) with c_hist(t*) = 0,</text>
  <text x="522" y="276" class="small">c_new(t*) = 1. Once committed to Parquet, t* is immediately queryable.</text>
  <text x="510" y="298" class="small"><tspan font-weight="bold">2. Retraction Erosion (Erasure):</tspan> Class t had c_hist(t) = k. A single erasure</text>
  <text x="522" y="315" class="small">reduces multiplicity to k - 1, retroactively exposing the remaining k - 1 rows.</text>
  <text x="510" y="339" class="small" font-weight="bold" fill="#991B1B">Requirement: Pre-commit gate must guarantee FN = 0 (Invariant I1) with</text>
  <text x="510" y="357" class="small" font-weight="bold" fill="#991B1B">zero historical Parquet file scans and bounded erosion audit logging.</text>
</svg>"""


def make_fig2() -> str:
    """Figure 2: Failure Modes of Native Lakehouse Metadata (Theorems 1, 2, and 4)."""
    # Panel A: Rigorous Non-Negative Sketch Noise & Impossibility
    # x_0 = 55 px (count = 0). 1 count = 4 px.
    # Gate threshold k = 5 -> x = 75 px.
    x0 = 55.0
    scale_px = 4.0
    y_base = 245.0
    y_peak = 140.0

    # Right-skewed Count-Min collision noise distribution for unpeered tuple (c_hist = 0)
    # Mode around count ~ 2, heavy positive tail extending past k = 5
    curve_pts = []
    fill_pts = [f"{x0 + 5.0 * scale_px},{y_base}"]
    for c_i in range(0, 52):
        c_val = float(c_i)
        x_pos = round(x0 + c_val * scale_px, 1)
        # Gamma/log-normal shaped positive noise tail: x * exp(-x / 8)
        dens = (c_val / 4.0) * math.exp(-(c_val - 2.0) / 7.0) if c_val >= 0.5 else 0.05
        dens = min(1.0, max(0.0, dens))
        y_pos = round(y_base - y_peak * dens, 1)
        curve_pts.append(f"{x_pos},{y_pos}")
        if c_val >= 5.0:
            fill_pts.append(f"{x_pos},{y_pos}")
    fill_pts.append(f"{round(x0 + 51.0 * scale_px, 1)},{y_base}")

    poly_curve = " ".join(curve_pts)
    poly_fill = " ".join(fill_pts)

    # Panel C 2D Morton Z-Order Fractal Curve Path
    # 4x4 Grid in box [680, 890] x [105, 255]
    # Cell spacing: dx = 60 px, dy = 45 px
    grid_x0 = 700.0
    grid_y0 = 240.0
    dx = 55.0
    dy = 42.0

    morton_pts = []
    for code in range(16):
        b0 = code & 1
        b1 = (code >> 1) & 1
        b2 = (code >> 2) & 1
        b3 = (code >> 3) & 1
        gx = (b2 << 1) | b0
        gy = (b3 << 1) | b1
        px = grid_x0 + gx * dx
        py = grid_y0 - gy * dy
        morton_pts.append(f"{px:.1f},{py:.1f}")
    morton_path = " ".join(morton_pts)

    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 375" width="960" height="375">
  <rect width="960" height="375" fill="#FFFFFF"/>
  {COMMON_STYLE}

  <!-- Panel A: Theorem 1 -->
  <rect x="18" y="16" width="298" height="342" fill="#FFFFFF" stroke="#D1D5DB" stroke-width="1"/>
  <text x="167" y="38" text-anchor="middle" class="subtitle">(a) Theorem 1: Sketch Noise &amp; Sampling Barrier</text>
  <text x="167" y="54" text-anchor="middle" class="caption">Frequency Sketch Collision &amp; Discretization at |D_W| = 2.37M</text>

  <!-- Axes Panel A -->
  <line x1="{x0}" y1="{y_base}" x2="295" y2="{y_base}" class="axis"/>
  <line x1="{x0}" y1="85" x2="{x0}" y2="{y_base}" class="axis"/>
  <text x="175" y="278" text-anchor="middle" class="small">Estimated Count c_hat_hist(t*) for Unpeered Tuple (c_hist = 0)</text>
  <text x="34" y="165" text-anchor="middle" class="small" transform="rotate(-90 34 165)">Density / Frequency</text>

  <!-- Mathematically exact shaded False Negative Region (c_hat >= k = 5) -->
  <polygon points="{poly_fill}" fill="#FEE2E2" stroke="none"/>
  <!-- Exact Non-Negative Positive Noise Curve -->
  <polyline points="{poly_curve}" class="line-navy"/>

  <!-- Threshold Line at c_hat = k = 5 (x = 75) -->
  <line x1="{x0 + 5.0 * scale_px}" y1="85" x2="{x0 + 5.0 * scale_px}" y2="{y_base}" class="line-crimson" stroke-dasharray="4,3"/>
  <text x="{x0 + 5.0 * scale_px + 4}" y="98" class="caption" fill="#991B1B" font-weight="bold">k = 5 Threshold</text>
  <text x="160" y="155" class="caption" fill="#991B1B" font-weight="bold">FN &gt; 0 Region</text>
  <text x="160" y="169" class="caption" fill="#991B1B">(Collision False Admission)</text>

  <!-- Discrete Theta / Horvitz-Thompson Discretization Spike Indicator -->
  <line x1="265" y1="110" x2="265" y2="{y_base}" stroke="#4B5563" stroke-width="2" stroke-dasharray="2,2"/>
  <polygon points="265,104 261,114 269,114" fill="#4B5563"/>
  <text x="265" y="96" text-anchor="middle" class="mono caption" fill="#374151" font-weight="bold">1/theta = 144.8</text>
  <text x="265" y="108" text-anchor="middle" class="caption" fill="#4B5563">(Theta Jump)</text>

  <!-- Ticks Panel A -->
  <text x="{x0}" y="258" text-anchor="middle" class="mono caption">0</text>
  <text x="{x0 + 5.0 * scale_px}" y="258" text-anchor="middle" class="mono caption">5</text>
  <text x="{x0 + 15.0 * scale_px}" y="258" text-anchor="middle" class="mono caption">15</text>
  <text x="{x0 + 30.0 * scale_px}" y="258" text-anchor="middle" class="mono caption">30</text>
  <text x="{x0 + 45.0 * scale_px}" y="258" text-anchor="middle" class="mono caption">45</text>

  <rect x="26" y="288" width="282" height="60" class="box-muted"/>
  <text x="32" y="305" class="caption"><tspan font-weight="bold">Aggregation Barrier:</tspan> Count-Min hash collisions with</text>
  <text x="32" y="320" class="caption">2.37M rows yield noise &gt;= k, admitting singletons (FN &gt; 0).</text>
  <text x="32" y="335" class="caption">Theta sketches discretize to 1/theta = 144.8 &gt;&gt; k (Var = 144.8).</text>

  <!-- Panel B: Theorem 2 -->
  <rect x="331" y="16" width="298" height="342" fill="#FFFFFF" stroke="#D1D5DB" stroke-width="1"/>
  <text x="480" y="38" text-anchor="middle" class="subtitle">(b) Theorem 2: Copula Degeneracy</text>
  <text x="480" y="54" text-anchor="middle" class="caption">Frechet-Hoeffding Lower Bound L = max(0, 1 - Sum delta_i)</text>

  <!-- Axes Panel B -->
  <line x1="395" y1="{y_base}" x2="610" y2="{y_base}" class="axis"/>
  <line x1="395" y1="85" x2="395" y2="{y_base}" class="axis"/>
  <text x="502" y="278" text-anchor="middle" class="small">Quasi-Identifier Dimensions (d)</text>
  <text x="348" y="165" text-anchor="middle" class="small" transform="rotate(-90 348 165)">Lower Bound L</text>

  <!-- Y Ticks Panel B -->
  <text x="389" y="93" text-anchor="end" class="mono caption">0.50</text>
  <text x="389" y="169" text-anchor="end" class="mono caption">0.25</text>
  <text x="389" y="245" text-anchor="end" class="mono caption">0.00</text>
  <line x1="395" y1="90" x2="610" y2="90" class="grid"/>
  <line x1="395" y1="166" x2="610" y2="166" class="grid"/>

  <!-- Plot points for d=1..6 -->
  <polyline points="414,90 449,245 484,245 519,245 554,245 589,245" class="line-navy"/>
  <circle cx="414" cy="90" r="4" fill="#1E3A8A"/>
  <circle cx="449" cy="245" r="4" fill="#991B1B"/>
  <circle cx="484" cy="245" r="4" fill="#991B1B"/>
  <circle cx="519" cy="245" r="4" fill="#991B1B"/>
  <circle cx="554" cy="245" r="4" fill="#991B1B"/>
  <circle cx="589" cy="245" r="4" fill="#991B1B"/>

  <text x="414" y="258" text-anchor="middle" class="mono caption">d=1</text>
  <text x="449" y="258" text-anchor="middle" class="mono caption">d=2</text>
  <text x="484" y="258" text-anchor="middle" class="mono caption">d=3</text>
  <text x="519" y="258" text-anchor="middle" class="mono caption">d=4</text>
  <text x="554" y="258" text-anchor="middle" class="mono caption">d=5</text>
  <text x="589" y="258" text-anchor="middle" class="mono caption">d=6</text>

  <text x="520" y="222" text-anchor="middle" class="caption" fill="#991B1B" font-weight="bold">Identical Collapse L = 0 for all d &gt;= 2</text>

  <rect x="343" y="288" width="274" height="60" class="box-muted"/>
  <text x="351" y="306" class="caption"><tspan font-weight="bold">Marginal Deficits:</tspan> For sex (delta_1=0.50), age (delta_2=0.85),</text>
  <text x="351" y="321" class="caption">and ZIP-3 (delta_3=0.99), Sum delta_i = 2.34 &gt;= 1.</text>
  <text x="351" y="336" class="caption">Bound clamps to L = 0, rejecting 100% of compliant batches.</text>

  <!-- Panel C: Theorem 4 -->
  <rect x="644" y="16" width="298" height="342" fill="#FFFFFF" stroke="#D1D5DB" stroke-width="1"/>
  <text x="793" y="38" text-anchor="middle" class="subtitle">(c) Theorem 4: Morton Dead-Space</text>
  <text x="793" y="54" text-anchor="middle" class="caption">True 2D Morton Z-Curve &amp; Cartesian Spoofing</text>

  <!-- 2D Bounding Frame for Grid -->
  <rect x="670" y="70" width="220" height="185" fill="#F9FAFB" stroke="#9CA3AF" stroke-width="1"/>

  <!-- Actual 2D Morton Fractal Curve -->
  <polyline points="{morton_path}" stroke="#9CA3AF" stroke-width="1.3" stroke-dasharray="3,3" fill="none"/>

  <!-- Cluster A at (0, 0) -> Morton code 0 -->
  <rect x="673" y="226" width="54" height="24" class="box-accent"/>
  <text x="700" y="242" text-anchor="middle" class="mono caption" fill="#1E3A8A" font-weight="bold">Cluster A</text>

  <!-- Cluster B at (3, 3) -> Morton code 15 -->
  <rect x="832" y="94" width="54" height="24" class="box-accent"/>
  <text x="859" y="110" text-anchor="middle" class="mono caption" fill="#1E3A8A" font-weight="bold">Cluster B</text>

  <!-- Cartesian Spoof x* at (0, 3) -> Morton code 10 -->
  <circle cx="{grid_x0}" cy="{grid_y0 - 3.0 * dy}" r="5" fill="#991B1B"/>
  <rect x="{grid_x0 + 8}" y="{grid_y0 - 3.0 * dy + 8}" width="118" height="28" fill="#FFFFFF" stroke="#991B1B" stroke-width="1"/>
  <text x="{grid_x0 + 67}" y="{grid_y0 - 3.0 * dy + 21}" text-anchor="middle" class="caption" fill="#991B1B" font-weight="bold">Cartesian Spoof x*</text>
  <text x="{grid_x0 + 67}" y="{grid_y0 - 3.0 * dy + 32}" text-anchor="middle" class="mono caption" fill="#991B1B" font-size="8.5px">Z=10 in [Z_min, Z_max]</text>

  <text x="782" y="274" text-anchor="middle" class="small">1D Span Encloses Void: Z_min=0 &lt; Z(x*)=10 &lt; Z_max=15</text>

  <rect x="656" y="288" width="274" height="60" class="box-muted"/>
  <text x="664" y="306" class="caption"><tspan font-weight="bold">Dead-Space Inflation:</tspan> Occupied ratio rho = O(2^(-(B-1)d)).</text>
  <text x="664" y="321" class="caption">Combining valid marginals lands Z(x*) in 1D span</text>
  <text x="664" y="336" class="caption">inducing 94%-100% slip rate without Stage 2 trie.</text>
</svg>"""


def make_fig3() -> str:
    """Figure 3: Aegis Dual-Stage Spatial-Trie Architecture and Normative Commit Protocol (Steps A - I)."""
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 515" width="960" height="515">
  <rect width="960" height="515" fill="#FFFFFF"/>
  {COMMON_STYLE}

  <!-- Phase 1 Container: Ingestion & Pre-Filtering -->
  <rect x="20" y="14" width="920" height="106" fill="#F9FAFB" stroke="#9CA3AF" stroke-width="1"/>
  <text x="34" y="33" class="subtitle">1. Pre-Evaluation Pipeline (Steps A - E)</text>

  <rect x="34" y="44" width="150" height="62" class="box"/>
  <text x="109" y="64" text-anchor="middle" class="label" font-weight="bold">Step A: Batch &amp; Scrub</text>
  <text x="109" y="80" text-anchor="middle" class="caption">Schema signature &amp; PII</text>
  <text x="109" y="94" text-anchor="middle" class="caption">regex / Luhn verification</text>

  <line x1="184" y1="75" x2="210" y2="75" class="line-solid" marker-end="url(#arrow)"/>

  <rect x="212" y="44" width="154" height="62" class="box"/>
  <text x="289" y="64" text-anchor="middle" class="label" font-weight="bold">Step B: Normalize</text>
  <text x="289" y="80" text-anchor="middle" class="caption">NFC Unicode, -0.0 float,</text>
  <text x="289" y="94" text-anchor="middle" class="caption">anchor QI validation</text>

  <line x1="366" y1="75" x2="392" y2="75" class="line-solid" marker-end="url(#arrow)"/>

  <rect x="394" y="44" width="160" height="62" class="box"/>
  <text x="474" y="64" text-anchor="middle" class="label" font-weight="bold">Step D: Generalize g(r)</text>
  <text x="474" y="80" text-anchor="middle" class="caption">Opt-in hierarchy mapping</text>
  <text x="474" y="94" text-anchor="middle" class="caption">(Write-Through PC-3)</text>

  <line x1="554" y1="75" x2="580" y2="75" class="line-solid" marker-end="url(#arrow)"/>

  <rect x="582" y="44" width="168" height="62" class="box"/>
  <text x="666" y="64" text-anchor="middle" class="label" font-weight="bold">Step D.2: Ingestion Filters</text>
  <text x="666" y="80" text-anchor="middle" class="caption">Per-source arrival baseline</text>
  <text x="666" y="94" text-anchor="middle" class="caption">60s rolling z-score rate limit</text>

  <line x1="750" y1="75" x2="776" y2="75" class="line-solid" marker-end="url(#arrow)"/>

  <rect x="778" y="44" width="152" height="62" class="box-accent"/>
  <text x="854" y="64" text-anchor="middle" class="label" font-weight="bold">Step E: Aggregate</text>
  <text x="854" y="80" text-anchor="middle" class="caption">Group by class t; count</text>
  <text x="854" y="94" text-anchor="middle" class="mono caption">c_batch(t) &amp; extract entities</text>

  <!-- Connector from Step E down to Step F -->
  <path d="M 854 106 L 854 124 L 135 124 L 135 152" class="line-solid" marker-end="url(#arrow)"/>

  <!-- Phase 2 Container: Dual-Stage Index Evaluation (Step F & Step G) -->
  <rect x="20" y="136" width="920" height="136" fill="#F9FAFB" stroke="#9CA3AF" stroke-width="1"/>
  <text x="34" y="153" class="subtitle">2. Dual-Stage Zero-I/O Evaluation Engine (Steps F - G)</text>

  <rect x="38" y="160" width="194" height="98" class="box"/>
  <text x="135" y="180" text-anchor="middle" class="label" font-weight="bold">Step F.1: Short-Circuit</text>
  <text x="135" y="198" text-anchor="middle" class="mono small">Is c_batch(t) &gt;= k?</text>
  <text x="135" y="217" text-anchor="middle" class="caption">If YES: Self-sufficient cohort;</text>
  <text x="135" y="231" text-anchor="middle" class="caption">admit directly to Step H</text>
  <text x="135" y="245" text-anchor="middle" class="caption">(Zero historical I/O)</text>

  <line x1="232" y1="209" x2="274" y2="209" class="line-solid" marker-end="url(#arrow)"/>
  <text x="253" y="201" text-anchor="middle" class="caption">No</text>

  <rect x="276" y="160" width="290" height="98" class="box-accent"/>
  <text x="421" y="180" text-anchor="middle" class="label" font-weight="bold">Step F.2: Stage 1 Spatial Void Gate</text>
  <text x="421" y="197" text-anchor="middle" class="small">NMI Cliques S_1..S_m (|S_j| &lt;= 3)</text>
  <text x="421" y="213" text-anchor="middle" class="caption">1. Domain check + Morton interval filter</text>
  <text x="421" y="228" text-anchor="middle" class="caption">2. Exact 3D bounding box refinement</text>
  <text x="421" y="244" text-anchor="middle" class="mono caption" fill="#1E3A8A">Outside any S_j =&gt; Proves c_hist^W(t) == 0</text>

  <line x1="566" y1="209" x2="618" y2="209" class="line-solid" marker-end="url(#arrow)"/>
  <text x="592" y="201" text-anchor="middle" class="caption">Unproven</text>

  <rect x="620" y="160" width="304" height="98" class="box-accent"/>
  <text x="772" y="180" text-anchor="middle" class="label" font-weight="bold">Step F.3: Stage 2 Prefix Trie (Authoritative)</text>
  <text x="772" y="197" text-anchor="middle" class="small">Sorted by ascending NDV; SmallNode (deg&lt;=32) / LargeNode</text>
  <text x="772" y="213" text-anchor="middle" class="mono small">c_hist = SpatialTrie.lookup(t, W)</text>
  <text x="772" y="228" text-anchor="middle" class="caption">Check c_hist + c_adm(t) &gt;= k &amp; Provenance &gt;= s_min</text>
  <text x="772" y="244" text-anchor="middle" class="caption">Step G: Fixpoint recompute on post-filter removals</text>

  <!-- Clear Intermediate Routing Zone (y = 272 to 348) -->
  <!-- Blue Path 1: From F.1 Short-Circuit to Protected Table -->
  <path d="M 135 258 L 135 288 L 360 288 L 360 380" class="line-navy" marker-end="url(#arrow-navy)"/>

  <!-- Blue Path 2: From Stage 2 Compliant to Protected Table -->
  <path d="M 720 258 L 720 288 L 410 288 L 410 380" class="line-navy" marker-end="url(#arrow-navy)"/>

  <!-- Blue Label Pill -->
  <rect x="360" y="278" width="360" height="20" fill="#FFFFFF" stroke="#1E3A8A" stroke-width="1" rx="3"/>
  <text x="540" y="292" text-anchor="middle" class="caption" fill="#1E3A8A" font-weight="bold">Admitted Partition A: c_adm &gt;= k or c_hist + c_adm &gt;= k (Step H Commit)</text>

  <!-- Red Path 1: From Stage 1 Void to Quarantine -->
  <path d="M 421 258 L 421 324 L 130 324 L 130 380" class="line-crimson" marker-end="url(#arrow-crimson)"/>

  <!-- Red Path 2: From Stage 2 Sub-k to Quarantine -->
  <path d="M 850 258 L 850 324 L 160 324 L 160 380" class="line-crimson" marker-end="url(#arrow-crimson)"/>

  <!-- Red Label Pill -->
  <rect x="360" y="314" width="360" height="20" fill="#FFFFFF" stroke="#991B1B" stroke-width="1" rx="3"/>
  <text x="540" y="328" text-anchor="middle" class="caption" fill="#991B1B" font-weight="bold">Sub-k Cohorts: c_hist == 0 or c_hist + c_adm &lt; k (Diverted to Quarantine)</text>

  <!-- Phase 3 Container: Commit, Quarantine & Audit (Steps H - I) -->
  <rect x="20" y="348" width="920" height="152" fill="#F9FAFB" stroke="#9CA3AF" stroke-width="1"/>
  <text x="34" y="367" class="subtitle">3. Storage Commit, Durable Quarantine &amp; State Protocol (Steps H - I)</text>

  <!-- Box 1: Quarantine & Spool -->
  <rect x="34" y="380" width="216" height="104" class="box-warn"/>
  <text x="142" y="401" text-anchor="middle" class="label" font-weight="bold">Durable Quarantine Store</text>
  <text x="142" y="418" text-anchor="middle" class="small">Isolated Sub-k &amp; AES Spool</text>
  <text x="142" y="434" text-anchor="middle" class="caption">Zero exposure in published table;</text>
  <text x="142" y="449" text-anchor="middle" class="caption">Idempotent background Reconciler</text>
  <text x="142" y="464" text-anchor="middle" class="caption">(Deterministic release-&lt;sha256&gt; ID)</text>

  <!-- Reconciler Promotion Connector from Box 1 to Box 2 -->
  <line x1="250" y1="432" x2="294" y2="432" class="line-navy" marker-end="url(#arrow-navy)"/>
  <text x="272" y="424" text-anchor="middle" class="caption" fill="#1E3A8A" font-weight="bold">Promote</text>

  <!-- Box 2: Protected Lakehouse Table -->
  <rect x="296" y="380" width="194" height="104" class="box"/>
  <text x="393" y="401" text-anchor="middle" class="label" font-weight="bold">Protected Lakehouse Table</text>
  <text x="393" y="418" text-anchor="middle" class="small">Step H: OCC Watermark Commit</text>
  <text x="393" y="434" text-anchor="middle" class="caption">Verify watermark CAS == W;</text>
  <text x="393" y="449" text-anchor="middle" class="caption">fail-closed spool after 4 retries</text>
  <text x="393" y="464" text-anchor="middle" class="caption">Iceberg / Delta / DuckDB / Oracle</text>

  <line x1="490" y1="432" x2="512" y2="432" class="line-solid" marker-end="url(#arrow)"/>

  <!-- Box 3: Step I State Protocol -->
  <rect x="514" y="380" width="208" height="104" class="box-accent"/>
  <text x="618" y="401" text-anchor="middle" class="label" font-weight="bold">Step I: State Application</text>
  <text x="618" y="418" text-anchor="middle" class="small">Invariant I2: trie &lt;= c_hist^W</text>
  <text x="618" y="434" text-anchor="middle" class="caption">Admit: Increment AFTER commit</text>
  <text x="618" y="449" text-anchor="middle" class="caption">Delete: Decrement BEFORE commit</text>
  <text x="618" y="464" text-anchor="middle" class="caption">+ Encrypted Snapshot (.aegissnap)</text>

  <line x1="722" y1="432" x2="746" y2="432" class="line-solid" marker-end="url(#arrow)"/>

  <!-- Box 4: Audit & Constant-Time Response -->
  <rect x="748" y="380" width="180" height="104" class="box"/>
  <text x="838" y="401" text-anchor="middle" class="label" font-weight="bold">Audit &amp; Side-Channel Floor</text>
  <text x="838" y="418" text-anchor="middle" class="small">SHA-256 + Ed25519 Ledger</text>
  <text x="838" y="434" text-anchor="middle" class="caption">Key-isolated hash chaining;</text>
  <text x="838" y="449" text-anchor="middle" class="caption">Padded execution to tau_floor</text>
  <text x="838" y="464" text-anchor="middle" class="caption">(AEG-ADV-006 timing defense)</text>
</svg>"""


def make_fig4() -> str:
    """Figure 4: Analysis of Streaming Cohort Coalescing vs. Durable Quarantine (ADR 0003)."""
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 350" width="960" height="350">
  <rect width="960" height="350" fill="#FFFFFF"/>
  {COMMON_STYLE}

  <!-- Panel A: Rejected Design -->
  <rect x="18" y="16" width="448" height="318" fill="#FFFFFF" stroke="#D1D5DB" stroke-width="1"/>
  <text x="242" y="38" text-anchor="middle" class="subtitle">(a) Rejected: Volatile In-Memory Coalescing Window (Delta tau = 200 ms)</text>

  <rect x="34" y="56" width="96" height="50" class="box"/>
  <text x="82" y="78" text-anchor="middle" class="label" font-weight="bold">Stream Writer</text>
  <text x="82" y="94" text-anchor="middle" class="caption">Micro-batches</text>

  <line x1="130" y1="81" x2="160" y2="81" class="line-solid" marker-end="url(#arrow)"/>

  <rect x="162" y="52" width="154" height="58" class="box-warn"/>
  <text x="239" y="73" text-anchor="middle" class="label" font-weight="bold" fill="#991B1B">Volatile Heap Buffer</text>
  <text x="239" y="89" text-anchor="middle" class="small" fill="#991B1B">Hold uncommitted rows</text>
  <text x="239" y="103" text-anchor="middle" class="caption" fill="#991B1B">Delta tau = 200 ms window</text>

  <line x1="316" y1="81" x2="346" y2="81" class="line-solid" marker-end="url(#arrow)"/>

  <rect x="348" y="56" width="104" height="50" class="box"/>
  <text x="400" y="78" text-anchor="middle" class="label" font-weight="bold">Deferred Gate</text>
  <text x="400" y="94" text-anchor="middle" class="caption">Evaluate at 200 ms</text>

  <!-- Three Failure Boxes -->
  <rect x="34" y="124" width="418" height="54" class="box-warn"/>
  <text x="44" y="145" class="small" font-weight="bold" fill="#991B1B">Vulnerability 1 (Window Crash Data Loss):</text>
  <text x="44" y="163" class="caption">Crash or container eviction during 200 ms window permanently loses acknowledged in-flight tuples.</text>

  <rect x="34" y="188" width="418" height="54" class="box-warn"/>
  <text x="44" y="209" class="small" font-weight="bold" fill="#991B1B">Vulnerability 2 (Micro-Burst Heap Exhaustion):</text>
  <text x="44" y="227" class="caption">Sudden traffic spikes buffer uncommitted rows in RAM, violating deterministic memory capacity bounds.</text>

  <rect x="34" y="252" width="418" height="66" class="box-warn"/>
  <text x="44" y="272" class="small" font-weight="bold" fill="#991B1B">Vulnerability 3 (ACK-Latency Timing Side-Channel):</text>
  <text x="44" y="290" class="caption">Populated classes return ACK in ~1.6 ms; novel singletons buffer for up to 200 ms.</text>
  <text x="44" y="306" class="caption">External observer submitting single probe record easily infers historical class presence.</text>

  <!-- Panel B: Accepted Design -->
  <rect x="484" y="16" width="458" height="318" fill="#FFFFFF" stroke="#D1D5DB" stroke-width="1"/>
  <text x="713" y="38" text-anchor="middle" class="subtitle">(b) Aegis: Instant Synchronous Gate + Durable Quarantine Spooling</text>

  <rect x="500" y="56" width="96" height="50" class="box"/>
  <text x="548" y="78" text-anchor="middle" class="label" font-weight="bold">Stream Writer</text>
  <text x="548" y="94" text-anchor="middle" class="caption">Micro-batches</text>

  <line x1="596" y1="81" x2="626" y2="81" class="line-solid" marker-end="url(#arrow)"/>

  <rect x="628" y="52" width="168" height="58" class="box-accent"/>
  <text x="712" y="72" text-anchor="middle" class="label" font-weight="bold">Synchronous Gate</text>
  <text x="712" y="88" text-anchor="middle" class="small">&lt; 2 ms Instant Evaluation</text>
  <text x="712" y="102" text-anchor="middle" class="caption">+ Constant-Time Response Floor</text>

  <line x1="796" y1="71" x2="826" y2="71" class="line-navy" marker-end="url(#arrow-navy)"/>
  <line x1="796" y1="91" x2="826" y2="91" class="line-crimson" marker-end="url(#arrow-crimson)"/>

  <rect x="828" y="46" width="100" height="36" class="box"/>
  <text x="878" y="68" text-anchor="middle" class="mono caption" font-weight="bold">Table D_W</text>

  <rect x="828" y="86" width="100" height="36" class="box-warn"/>
  <text x="878" y="103" text-anchor="middle" class="mono caption" font-weight="bold" fill="#991B1B">Quarantine</text>
  <text x="878" y="116" text-anchor="middle" class="caption">Isolated DB Table</text>

  <!-- Three Guarantee Boxes -->
  <rect x="500" y="132" width="426" height="50" class="box-muted"/>
  <text x="512" y="152" class="small" font-weight="bold" fill="#1E3A8A">Guarantee 1 (Crash Durability &amp; Zero Window Loss):</text>
  <text x="512" y="169" class="caption">Every acknowledged row is synchronously committed to D_W, Quarantine, or emergency spool.</text>

  <rect x="500" y="192" width="426" height="50" class="box-muted"/>
  <text x="512" y="212" class="small" font-weight="bold" fill="#1E3A8A">Guarantee 2 (Timing Side-Channel Defense, AEG-ADV-006):</text>
  <text x="512" y="229" class="caption">Padded execution to tau_floor equalizes admit/quarantine RTT distributions across all verdicts.</text>

  <rect x="500" y="252" width="426" height="66" class="box-muted"/>
  <text x="512" y="272" class="small" font-weight="bold" fill="#1E3A8A">Guarantee 3 (Idempotent Cohort Promotion):</text>
  <text x="512" y="290" class="caption">Reconciler daemon continuously monitors watermarks and promotes quarantined cohorts</text>
  <text x="512" y="306" class="caption">into D_W via idempotent CAS transitions once cumulative arrivals reach k.</text>
</svg>"""


def make_fig5() -> str:
    """Figure 5: Empirical Multi-Threaded Scaling & Batch-Size Latency Sweep."""
    def y_tp(val_m: float) -> float:
        return round(270.0 - (val_m / 6.5) * 200.0, 1)

    xs_a = [95, 172, 250, 328, 406]
    nyc_m = [0.617241, 1.230693, 2.453607, 4.096161, 5.777581]
    zipf_m = [0.592274, 1.182722, 2.269194, 4.311349, 5.356680]
    threads = [1, 2, 4, 8, 16]

    # Ideal linear scaling reference line based on 1T base (0.617M * T capped at 6.0M for display)
    ideal_pts = " ".join(f"{x},{y_tp(min(6.2, 0.617241 * t))}" for x, t in zip(xs_a, threads))

    nyc_pts = " ".join(f"{x},{y_tp(v)}" for x, v in zip(xs_a, nyc_m))
    zipf_pts = " ".join(f"{x},{y_tp(v)}" for x, v in zip(xs_a, zipf_m))
    y_target = y_tp(1.0)

    # Y-axis for Latency: log10 scale from 0.01 ms (-2.0) to 316 ms (+2.5)
    # Range = 4.5 decades. 270 px down to 70 px (span = 200 px).
    def y_lat(ms: float) -> float:
        log_v = math.log10(ms)
        return round(270.0 - ((log_v - (-2.0)) / 4.5) * 200.0, 1)

    xs_b = [565, 648, 731, 814, 897]
    p50_ms = [0.044, 0.059, 0.178, 1.631, 16.42]
    p99_ms = [0.057, 0.075, 0.216, 1.654, 17.39]

    p50_pts = " ".join(f"{x},{y_lat(v)}" for x, v in zip(xs_b, p50_ms))
    p99_pts = " ".join(f"{x},{y_lat(v)}" for x, v in zip(xs_b, p99_ms))
    y_2ms = y_lat(2.0)

    nyc_label_offsets = [(20, 4), (0, -10), (0, -10), (22, 10), (0, -10)]
    zipf_label_offsets = [(0, 14), (0, 14), (0, 14), (-22, -8), (0, 14)]

    circles_nyc = "\n  ".join(
        f'<circle cx="{x}" cy="{y_tp(v)}" r="3.8" fill="#1E3A8A"/>'
        f'<text x="{x+dx}" y="{y_tp(v)+dy}" text-anchor="middle" class="mono caption" fill="#1E3A8A" font-weight="bold">{v:.2f}M</text>'
        for (x, v), (dx, dy) in zip(zip(xs_a, nyc_m), nyc_label_offsets)
    )
    circles_zipf = "\n  ".join(
        f'<rect x="{x-3.2}" y="{y_tp(v)-3.2}" width="6.4" height="6.4" fill="#4B5563"/>'
        f'<text x="{x+dx}" y="{y_tp(v)+dy}" text-anchor="middle" class="mono caption" fill="#4B5563">{v:.2f}M</text>'
        for (x, v), (dx, dy) in zip(zip(xs_a, zipf_m), zipf_label_offsets)
    )

    circles_p50 = "\n  ".join(
        f'<circle cx="{x}" cy="{y_lat(v)}" r="3.5" fill="#1E3A8A"/>'
        for x, v in zip(xs_b, p50_ms)
    )
    p99_offsets = [(12, -7), (0, -8), (0, -8), (28, 10), (-12, -8)]
    circles_p99 = "\n  ".join(
        f'<rect x="{x-3.2}" y="{y_lat(v)-3.2}" width="6.4" height="6.4" fill="#991B1B"/>'
        f'<text x="{x+dx}" y="{y_lat(v)+dy}" text-anchor="middle" class="mono caption" fill="#991B1B" font-weight="bold">{v}ms</text>'
        for (x, v), (dx, dy) in zip(zip(xs_b, p99_ms), p99_offsets)
    )

    # 2-vCPU tail latency comparison point at N=1000
    y_cloud_p99 = y_lat(130.4)

    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 360" width="960" height="360">
  <rect width="960" height="360" fill="#FFFFFF"/>
  {COMMON_STYLE}

  <!-- Panel A -->
  <rect x="20" y="16" width="445" height="328" fill="#FFFFFF" stroke="#D1D5DB" stroke-width="1"/>
  <text x="242" y="38" text-anchor="middle" class="subtitle">(a) Multi-Threaded Evaluation Throughput (k = 5)</text>

  <!-- Grid & Axes Panel A -->
  <line x1="75" y1="270" x2="435" y2="270" class="axis"/>
  <line x1="75" y1="65" x2="75" y2="270" class="axis"/>
  <line x1="75" y1="{y_tp(2.0)}" x2="435" y2="{y_tp(2.0)}" class="grid"/>
  <line x1="75" y1="{y_tp(4.0)}" x2="435" y2="{y_tp(4.0)}" class="grid"/>
  <line x1="75" y1="{y_tp(6.0)}" x2="435" y2="{y_tp(6.0)}" class="grid"/>

  <!-- Ideal Scaling Reference Line -->
  <polyline points="{ideal_pts}" stroke="#9CA3AF" stroke-width="1.3" stroke-dasharray="4,4" fill="none"/>
  <text x="265" y="{y_tp(4.5)}" class="caption" fill="#6B7280" transform="rotate(-38 265 {y_tp(4.5)})">Ideal Linear Scaling</text>

  <!-- Target Line 1.0M rows/s -->
  <line x1="75" y1="{y_target}" x2="435" y2="{y_target}" class="line-crimson" stroke-dasharray="5,3"/>
  <text x="430" y="{y_target - 5}" text-anchor="end" class="caption" fill="#991B1B" font-weight="bold">Target Threshold (1.0M rows/s)</text>

  <!-- Polylines Panel A -->
  <polyline points="{nyc_pts}" class="line-navy"/>
  <polyline points="{zipf_pts}" stroke="#4B5563" stroke-width="1.6" fill="none"/>

  {circles_nyc}
  {circles_zipf}

  <!-- X Ticks Panel A (Explicit note: log2 scale) -->
  <text x="95" y="286" text-anchor="middle" class="mono caption">1T</text>
  <text x="172" y="286" text-anchor="middle" class="mono caption">2T</text>
  <text x="250" y="286" text-anchor="middle" class="mono caption">4T</text>
  <text x="328" y="286" text-anchor="middle" class="mono caption">8T</text>
  <text x="406" y="286" text-anchor="middle" class="mono caption">16T</text>
  <text x="250" y="304" text-anchor="middle" class="small">Worker Threads (log_2 scale; 8 physical Zen 3 cores + SMT)</text>

  <!-- Y Ticks Panel A -->
  <text x="68" y="274" text-anchor="end" class="mono caption">0.0M</text>
  <text x="68" y="{y_tp(2.0)+4}" text-anchor="end" class="mono caption">2.0M</text>
  <text x="68" y="{y_tp(4.0)+4}" text-anchor="end" class="mono caption">4.0M</text>
  <text x="68" y="{y_tp(6.0)+4}" text-anchor="end" class="mono caption">6.0M</text>
  <text x="28" y="165" text-anchor="middle" class="small" transform="rotate(-90 28 165)">Throughput (Millions of Rows / sec)</text>

  <!-- Legend Panel A -->
  <circle cx="85" cy="324" r="3.5" fill="#1E3A8A"/>
  <text x="94" y="328" class="caption" font-weight="bold">nyc_taxi (7 QIs)</text>
  <rect x="180" y="320.8" width="6.4" height="6.4" fill="#4B5563"/>
  <text x="192" y="328" class="caption" font-weight="bold">synthetic_zipf (s = 1.25)</text>

  <!-- Panel B -->
  <rect x="495" y="16" width="445" height="328" fill="#FFFFFF" stroke="#D1D5DB" stroke-width="1"/>
  <text x="717" y="38" text-anchor="middle" class="subtitle">(b) Evaluation Latency vs. Batch Size (Log-Log Scale)</text>

  <!-- Grid & Axes Panel B -->
  <line x1="550" y1="270" x2="915" y2="270" class="axis"/>
  <line x1="550" y1="65" x2="550" y2="270" class="axis"/>

  <line x1="550" y1="{y_lat(0.01)}" x2="915" y2="{y_lat(0.01)}" class="grid"/>
  <line x1="550" y1="{y_lat(0.1)}" x2="915" y2="{y_lat(0.1)}" class="grid"/>
  <line x1="550" y1="{y_lat(1.0)}" x2="915" y2="{y_lat(1.0)}" class="grid"/>
  <line x1="550" y1="{y_lat(10.0)}" x2="915" y2="{y_lat(10.0)}" class="grid"/>
  <line x1="550" y1="{y_lat(100.0)}" x2="915" y2="{y_lat(100.0)}" class="grid"/>

  <!-- 2.0 ms Target Marker at N=1000 -->
  <line x1="770" y1="{y_2ms}" x2="855" y2="{y_2ms}" class="line-crimson" stroke-dasharray="4,3"/>
  <text x="795" y="{y_2ms - 5}" text-anchor="end" class="caption" fill="#991B1B" font-weight="bold">p99 Target &lt;= 2.0 ms (N=1,000)</text>

  <!-- Polylines Panel B -->
  <polyline points="{p50_pts}" class="line-navy"/>
  <polyline points="{p99_pts}" stroke="#991B1B" stroke-width="1.6" fill="none"/>

  {circles_p50}
  {circles_p99}

  <!-- 2-vCPU Jitter Marker at N=1000 -->
  <circle cx="814" cy="{y_cloud_p99}" r="5.0" fill="none" stroke="#991B1B" stroke-width="1.8"/>
  <line x1="814" y1="{y_lat(1.654) - 5}" x2="814" y2="{y_cloud_p99 + 6}" stroke="#991B1B" stroke-width="1.2" stroke-dasharray="2,2"/>
  <rect x="714" y="{y_cloud_p99 - 26}" width="200" height="20" fill="#FFFFFF" stroke="#991B1B" stroke-width="0.8"/>
  <text x="814" y="{y_cloud_p99 - 12}" text-anchor="middle" class="caption" fill="#991B1B" font-weight="bold">2-vCPU Cloud p99: 130.4 ms (78.8x Jitter)</text>

  <!-- X Ticks Panel B -->
  <text x="565" y="286" text-anchor="middle" class="mono caption">N=1</text>
  <text x="648" y="286" text-anchor="middle" class="mono caption">N=10</text>
  <text x="731" y="286" text-anchor="middle" class="mono caption">N=100</text>
  <text x="814" y="286" text-anchor="middle" class="mono caption">N=1,000</text>
  <text x="897" y="286" text-anchor="middle" class="mono caption">N=10,000</text>
  <text x="732" y="304" text-anchor="middle" class="small">Candidate Batch Size N (Log Scale)</text>

  <!-- Y Ticks Panel B -->
  <text x="542" y="{y_lat(0.01)+4}" text-anchor="end" class="mono caption">0.01 ms</text>
  <text x="542" y="{y_lat(0.1)+4}" text-anchor="end" class="mono caption">0.1 ms</text>
  <text x="542" y="{y_lat(1.0)+4}" text-anchor="end" class="mono caption">1.0 ms</text>
  <text x="542" y="{y_lat(10.0)+4}" text-anchor="end" class="mono caption">10.0 ms</text>
  <text x="542" y="{y_lat(100.0)+4}" text-anchor="end" class="mono caption">100 ms</text>
  <text x="502" y="165" text-anchor="middle" class="small" transform="rotate(-90 502 165)">Batch Latency (ms)</text>

  <!-- Legend Panel B -->
  <circle cx="560" cy="324" r="3.5" fill="#1E3A8A"/>
  <text x="570" y="328" class="caption" font-weight="bold">Dedicated Server p50</text>
  <rect x="710" y="320.8" width="6.4" height="6.4" fill="#991B1B"/>
  <text x="722" y="328" class="caption" font-weight="bold">Dedicated Server p99</text>
</svg>"""


def make_fig6() -> str:
    """Figure 6: Extended 5,000,000-Row Streaming Soak Test Telemetry (50,000 Batches)."""
    # Synchronized with Table 10 and soak_test_server.json
    iters = [500, 2500, 5000, 10000, 15000, 20000, 25000, 30000, 35000, 40000, 45000, 50000]
    rss_mb = [275.2, 277.0, 306.2, 326.0, 327.7, 325.2, 324.9, 334.3, 327.8, 346.3, 338.1, 346.4]
    rows_m = [0.05, 0.25, 0.50, 1.00, 1.50, 2.00, 2.50, 3.00, 3.50, 4.00, 4.50, 5.00]

    def x_it(it: int) -> float:
        return round(90.0 + (it / 50000.0) * 760.0, 1)

    def y_rss(mb: float) -> float:
        return round(265.0 - ((mb - 200.0) / 200.0) * 195.0, 1)

    def y_rows(m: float) -> float:
        return round(265.0 - (m / 5.0) * 195.0, 1)

    rss_pts = " ".join(f"{x_it(i)},{y_rss(r)}" for i, r in zip(iters, rss_mb))
    row_pts = " ".join(f"{x_it(i)},{y_rows(m)}" for i, m in zip(iters, rows_m))

    rss_nodes = "\n  ".join(
        f'<circle cx="{x_it(i)}" cy="{y_rss(r)}" r="3.5" fill="#1E3A8A"/>'
        for i, r in zip(iters, rss_mb)
    )
    row_nodes = "\n  ".join(
        f'<rect x="{x_it(i)-3}" y="{y_rows(m)-3}" width="6" height="6" fill="#4B5563"/>'
        for i, m in zip(iters, rows_m)
    )

    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 365" width="960" height="365">
  <rect width="960" height="365" fill="#FFFFFF"/>
  {COMMON_STYLE}

  <rect x="20" y="16" width="920" height="330" fill="#FFFFFF" stroke="#D1D5DB" stroke-width="1"/>

  <!-- Steady-State Plateau Shaded Band (324.9 MB to 346.4 MB from iter 10,000 to 50,000) -->
  <rect x="{x_it(10000)}" y="{y_rss(346.4)}" width="{x_it(50000) - x_it(10000)}" height="{y_rss(324.9) - y_rss(346.4)}" fill="#DBEAFE" opacity="0.55"/>
  <text x="{x_it(23000)}" y="{y_rss(346.4) - 8}" text-anchor="middle" class="caption" fill="#1E3A8A" font-weight="bold">Steady-State RSS Drift Band: [324.9, 346.4] MB (+6.25% across final 4,000,000 rows)</text>

  <!-- Grid & Axes -->
  <line x1="90" y1="265" x2="850" y2="265" class="axis"/>
  <line x1="90" y1="70" x2="90" y2="265" class="axis"/>
  <line x1="850" y1="70" x2="850" y2="265" class="axis"/>

  <line x1="90" y1="{y_rss(250)}" x2="850" y2="{y_rss(250)}" class="grid"/>
  <line x1="90" y1="{y_rss(300)}" x2="850" y2="{y_rss(300)}" class="grid"/>
  <line x1="90" y1="{y_rss(350)}" x2="850" y2="{y_rss(350)}" class="grid"/>
  <line x1="90" y1="{y_rss(400)}" x2="850" y2="{y_rss(400)}" class="grid"/>

  <!-- Left Y Axis Ticks (RSS MB) -->
  <text x="82" y="269" text-anchor="end" class="mono caption">200 MB</text>
  <text x="82" y="{y_rss(250)+4}" text-anchor="end" class="mono caption">250 MB</text>
  <text x="82" y="{y_rss(300)+4}" text-anchor="end" class="mono caption">300 MB</text>
  <text x="82" y="{y_rss(350)+4}" text-anchor="end" class="mono caption">350 MB</text>
  <text x="82" y="{y_rss(400)+4}" text-anchor="end" class="mono caption">400 MB</text>
  <text x="34" y="165" text-anchor="middle" class="small" fill="#1E3A8A" font-weight="bold" transform="rotate(-90 34 165)">Process Memory RSS (MB)</text>

  <!-- Right Y Axis Ticks (Cumulative Evaluated Rows) -->
  <text x="858" y="269" text-anchor="start" class="mono caption">0.0M</text>
  <text x="858" y="{y_rows(1.25)+4}" text-anchor="start" class="mono caption">1.25M</text>
  <text x="858" y="{y_rows(2.50)+4}" text-anchor="start" class="mono caption">2.50M</text>
  <text x="858" y="{y_rows(3.75)+4}" text-anchor="start" class="mono caption">3.75M</text>
  <text x="858" y="{y_rows(5.00)+4}" text-anchor="start" class="mono caption">5.00M</text>
  <text x="918" y="165" text-anchor="middle" class="small" fill="#4B5563" font-weight="bold" transform="rotate(90 918 165)">Cumulative Evaluated Rows</text>

  <!-- X Axis Ticks (Batches) -->
  <line x1="{x_it(10000)}" y1="265" x2="{x_it(10000)}" y2="270" class="axis"/>
  <line x1="{x_it(20000)}" y1="265" x2="{x_it(20000)}" y2="270" class="axis"/>
  <line x1="{x_it(30000)}" y1="265" x2="{x_it(30000)}" y2="270" class="axis"/>
  <line x1="{x_it(40000)}" y1="265" x2="{x_it(40000)}" y2="270" class="axis"/>
  <line x1="{x_it(50000)}" y1="265" x2="{x_it(50000)}" y2="270" class="axis"/>

  <text x="90" y="282" text-anchor="middle" class="mono caption">0</text>
  <text x="{x_it(10000)}" y="282" text-anchor="middle" class="mono caption">10k</text>
  <text x="{x_it(20000)}" y="282" text-anchor="middle" class="mono caption">20k</text>
  <text x="{x_it(30000)}" y="282" text-anchor="middle" class="mono caption">30k</text>
  <text x="{x_it(40000)}" y="282" text-anchor="middle" class="mono caption">40k</text>
  <text x="{x_it(50000)}" y="282" text-anchor="middle" class="mono caption">50k</text>
  <text x="470" y="298" text-anchor="middle" class="small">Streaming Evaluation Batches (100 rows/batch; 199 restarts, 499 write faults)</text>

  <!-- Data Series -->
  <polyline points="{rss_pts}" class="line-navy"/>
  <polyline points="{row_pts}" stroke="#4B5563" stroke-width="1.6" stroke-dasharray="4,3" fill="none"/>

  {rss_nodes}
  {row_nodes}

  <!-- Annotations & Legend -->
  <circle cx="100" cy="326" r="3.5" fill="#1E3A8A"/>
  <text x="110" y="330" class="caption" font-weight="bold">Process Memory RSS (MB): Buffer cache warm-up (0 - 10k), then flat drift band</text>
  <rect x="580" y="322.8" width="6.4" height="6.4" fill="#4B5563"/>
  <text x="592" y="330" class="caption" font-weight="bold">Cumulative Stream Admissions (5,000,000 rows)</text>
</svg>"""


def main() -> None:
    figures = [
        ("fig1_aggregation_barrier_and_drift", make_fig1()),
        ("fig2_metadata_impossibility_regimes", make_fig2()),
        ("fig3_aegis_dual_stage_architecture", make_fig3()),
        ("fig4_coalescing_vs_durable_quarantine", make_fig4()),
        ("fig5_multithreaded_scaling_and_batch_latency", make_fig5()),
        ("fig6_soak_test_stability_and_rss", make_fig6()),
    ]

    gallery_blocks = []
    for name, svg_content in figures:
        svg_path = OUT_DIR / f"{name}.svg"
        svg_path.write_text(svg_content, encoding="utf-8")
        print(f"Wrote {svg_path}")
        gallery_blocks.append(f"""
        <div class="fig-card" id="{name}">
          {svg_content}
        </div>
        """)

    gallery_html = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8"/>
  <title>Aegis Research Paper Figures Gallery</title>
  <style>
    body {{
      margin: 0;
      padding: 24px;
      background: #FFFFFF;
      color: #111827;
      font-family: 'Liberation Serif', 'Times New Roman', serif;
    }}
    .fig-card {{
      margin: 0 auto 36px auto;
      width: 960px;
      background: #FFFFFF;
      padding: 0;
    }}
  </style>
</head>
<body>
  {''.join(gallery_blocks)}
</body>
</html>
"""
    gallery_path = OUT_DIR / "figures_gallery.html"
    gallery_path.write_text(gallery_html, encoding="utf-8")
    print(f"Wrote {gallery_path}")

    # Generate individual HTML files and rasterize to PNG via headless Chrome
    for name, svg_content in figures:
        m = re.search(r'viewBox="0 0 (\d+) (\d+)"', svg_content)
        w = int(m.group(1)) if m else 960
        h = int(m.group(2)) if m else 430
        indiv_html = f"""<!DOCTYPE html>
<html>
<head>
<meta charset="UTF-8"/>
<style>
  * {{ margin: 0; padding: 0; box-sizing: border-box; }}
  html, body {{ width: {w}px; height: {h}px; overflow: hidden; background: #FFFFFF; }}
</style>
</head>
<body>
{svg_content}
</body>
</html>"""
        html_file = OUT_DIR / f"{name}.html"
        html_file.write_text(indiv_html, encoding="utf-8")

        png_file = OUT_DIR / f"{name}.png"
        cmd = [
            "google-chrome",
            "--headless=new",
            "--disable-gpu",
            "--no-sandbox",
            f"--window-size={w},{h}",
            "--force-device-scale-factor=2",
            f"--screenshot={png_file}",
            str(html_file),
        ]
        res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if res.returncode == 0:
            print(f"Rendered PNG: {png_file}")
        else:
            print(f"Warning: Chrome screenshot failed for {name}")


if __name__ == "__main__":
    main()
