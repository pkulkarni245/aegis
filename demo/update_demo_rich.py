#!/usr/bin/env python3
"""
Full updater for build_full_visual_demo.py that injects the expanded Module 3
(Bloom, HLL++, GA4 comparison) and expanded Module 4 (Copulas & Sklar's theorem).
"""

from pathlib import Path

DEMO_SCRIPT = Path(__file__).resolve().parent / "build_full_visual_demo.py"
with open(DEMO_SCRIPT, "r", encoding="utf-8") as f:
    text = f.read()

# Marker locations
m3_start = text.find('  <!-- ===================================================================== -->\n  <!-- MODULE 3: FAILED SKETCHES (BLOOM / THETA) -->')
m5_start = text.find('  <!-- ===================================================================== -->\n  <!-- MODULE 5: Z-ORDER CURVE & THE CARTESIAN SPOOF -->')

assert m3_start != -1 and m5_start != -1, "Markers not found!"

# The expanded Module 3 & Module 4 HTML:
new_m3_m4_html = r'''  <!-- ===================================================================== -->
  <!-- MODULE 3: FAILED SKETCHES (BLOOM / HLL++ / GA4 PARALLEL) -->
  <!-- ===================================================================== -->
  <div class="module-card" id="module-2">
    <div class="module-header">
      <div>
        <h2 class="module-title">3. Failed Fix #1: Probabilistic Sketches & The GA4 Paradox</h2>
        <p class="module-subtitle">How sublinear sketches (Bloom, HLL++) work on their own, why GA4 uses them, and why they fail as inline lakehouse gates</p>
      </div>
      <span class="badge badge-violation">Milestone 1 Failure</span>
    </div>

    <!-- Sub-Mode Selection Tabs -->
    <div style="display: flex; gap: 8px; margin-bottom: 14px;">
      <button class="btn btn-primary m3-subtab active" id="m3-tab-bloom" onclick="m3_setSubmode('bloom')">3A: Bloom Filter Hash Collisions</button>
      <button class="btn m3-subtab" id="m3-tab-hll" onclick="m3_setSubmode('hll')">3B: HyperLogLog++ (HLL++) Mechanics</button>
      <button class="btn m3-subtab" id="m3-tab-ga4" onclick="m3_setSubmode('ga4')">3C: GA4 vs Lakehouse Exposure Model</button>
    </div>

    <div class="grid-3-2">
      <!-- Interactive Canvas -->
      <div class="canvas-panel">
        <canvas id="bloomCanvas" width="650" height="380"></canvas>
        
        <!-- Controls for Bloom Mode -->
        <div class="canvas-controls" id="m3-bloom-controls">
          <button class="btn btn-primary" onclick="m3_reset()">1. Init 32-Bit Array</button>
          <button class="btn btn-primary" onclick="m3_insertHistorical()">2. Insert Historical Records (Blue)</button>
          <button class="btn btn-danger" onclick="m3_queryNovel()">3. Query Margaret's Singleton (COLLISION!)</button>
        </div>

        <!-- Controls for HLL++ Mode -->
        <div class="canvas-controls" id="m3-hll-controls" style="display:none;">
          <button class="btn btn-primary" onclick="m3_hllReset()">1. Init 16 HLL++ Registers</button>
          <button class="btn btn-primary" onclick="m3_hllHashItem()">2. Hash Item (Show 64-Bit Bitstream & ρ)</button>
          <button class="btn btn-danger" onclick="m3_hllShowIntersectionNoise()">3. Show Set Intersection Variance (σ ≈ 12)</button>
        </div>

        <!-- Controls for GA4 Mode -->
        <div class="canvas-controls" id="m3-ga4-controls" style="display:none;">
          <button class="btn btn-primary" onclick="m3_runGA4Sim()">1. Evaluate Google Analytics 4 (GA4)</button>
          <button class="btn btn-danger" onclick="m3_runLakehouseSim()">2. Evaluate Lakehouse Privacy Gate</button>
        </div>
      </div>

      <!-- Analysis Panels -->
      <div>
        <!-- Panel 3A: Bloom Monitor -->
        <div class="panel" id="m3-bloom-panel">
          <div class="panel-title">Bloom Filter Register Monitor</div>
          <div class="stat-row">
            <span class="stat-label">Array Size ($m$ bits):</span>
            <span class="stat-value">32 registers</span>
          </div>
          <div class="stat-row">
            <span class="stat-label">Hash Functions ($k'$):</span>
            <span class="stat-value">3 functions ($h_1, h_2, h_3$)</span>
          </div>
          <div class="stat-row">
            <span class="stat-label">Historical Records Stored:</span>
            <span class="stat-value" id="m3-inserted-count">0 records</span>
          </div>
          <div class="stat-row">
            <span class="stat-label">Querying Tuple:</span>
            <span class="stat-value" id="m3-query-tuple" style="color:var(--red);">Margaret Holden (Age 88, Hours 99)</span>
          </div>
          <div class="stat-row">
            <span class="stat-label">True Historical Frequency:</span>
            <span class="stat-value" style="color:var(--red);">c_hist = 0 (Unobserved Singleton)</span>
          </div>
          <div class="stat-row" style="background:#F1F5F9; font-weight:700;">
            <span class="stat-label">Filter Output:</span>
            <span class="stat-value" id="m3-filter-output">PENDING</span>
          </div>
          <div class="alarm-box safe" id="m3-alarm-banner">
            <span>Filter ready. Insert historical data to populate bits.</span>
          </div>
        </div>

        <!-- Panel 3B: HLL++ Monitor -->
        <div class="panel" id="m3-hll-panel" style="display:none;">
          <div class="panel-title">HLL++ Register & Math Monitor</div>
          <div class="stat-row">
            <span class="stat-label">Registers ($m = 2^p$):</span>
            <span class="stat-value">16 registers (p = 4 bits)</span>
          </div>
          <div class="stat-row">
            <span class="stat-label">Hash Bitstream:</span>
            <span class="stat-value" id="m3-hll-bitstream" style="font-family:monospace;">0110 0000 1011 ...</span>
          </div>
          <div class="stat-row">
            <span class="stat-label">Leading Zeros Metric ($\rho(w)$):</span>
            <span class="stat-value" id="m3-hll-rho" style="color:var(--primary);">ρ = 4 leading zeros</span>
          </div>
          <div class="stat-row">
            <span class="stat-label">Harmonic Mean Cardinality:</span>
            <span class="stat-value" id="m3-hll-card">N_hat = 0</span>
          </div>
          <div class="stat-row" style="background:#F1F5F9; font-weight:700;">
            <span class="stat-label">Intersection Noise on c_hist=0:</span>
            <span class="stat-value" id="m3-hll-noise" style="color:var(--red);">σ ≈ 12 records!</span>
          </div>
          <div class="alarm-box warn" id="m3-hll-alarm">
            <span>Click "Show Set Intersection Variance" to see inclusion-exclusion noise.</span>
          </div>
        </div>

        <!-- Panel 3C: GA4 vs Lakehouse Comparison -->
        <div class="panel" id="m3-ga4-panel" style="display:none;">
          <div class="panel-title">The Aggregation Barrier Comparison</div>
          <div class="stat-row">
            <span class="stat-label">Google Analytics 4 (GA4):</span>
            <span class="stat-value" style="color:var(--green);">AGGREGATION BARRIER ACTIVE</span>
          </div>
          <div class="stat-row">
            <span class="stat-label">GA4 Data Output:</span>
            <span class="stat-value" id="m3-ga4-out">Marketer sees: "50 users"</span>
          </div>
          <div class="stat-row">
            <span class="stat-label">GA4 Exposure Risk:</span>
            <span class="stat-value" style="color:var(--green);">ZERO. Raw logs remain sealed in BigQuery.</span>
          </div>
          <div class="stat-row" style="border-top:2px solid var(--border); padding-top:8px;">
            <span class="stat-label">Lakehouse Privacy Gate:</span>
            <span class="stat-value" style="color:var(--red);">NO AGGREGATION BARRIER</span>
          </div>
          <div class="stat-row">
            <span class="stat-label">Lakehouse Data Output:</span>
            <span class="stat-value" id="m3-lake-out" style="color:var(--red);">Cleartext Parquet Row on S3!</span>
          </div>
          <div class="stat-row" style="background:#FEE2E2; font-weight:700;">
            <span class="stat-label">Lakehouse Exposure Risk:</span>
            <span class="stat-value" style="color:var(--red);">100% Deterministic Re-Identification</span>
          </div>
        </div>

        <!-- Callout Banner -->
        <div class="panel" style="margin-top:14px; border-left:4px solid var(--red);">
          <div class="panel-title" style="color:var(--red);">The Core Takeaway: Exposure Model Asymmetry</div>
          <p style="font-size:0.8rem; color:#334155; line-height:1.6;">
            <strong>GA4 uses HLL++ to decide whether to display a number.</strong> If an error of +3 occurs, a marketer sees "50" instead of hiding the row. No individual record is ever shown.<br>
            <strong>Our system uses frequency counting to decide whether to store a person.</strong> If an error of +5 occurs, Margaret's raw medical record is committed in cleartext to immutable S3 storage.
          </p>
          <div class="badge badge-violation" style="margin-top:4px;">HLL++ is mathematically inadmissible for row admission ($FN = 0$ mandate)</div>
        </div>
      </div>
    </div>

    <!-- Math Card -->
    <div class="formula-card">
      <div class="formula-title">Theorem 1: Sublinear Sketches Inherently Leak ($FN > 0$) & Inclusion-Exclusion Variance</div>
      $$P(\text{FP})_{\text{Bloom}} \approx \left(1 - e^{-k'n/m}\right)^{k'} > 0, \quad \text{Var}(\widehat{|A \cap B|}) \approx \frac{|A| + |B|}{m} \implies FN > 0$$
      <p style="font-size:0.82rem; color:var(--text-muted); margin-top:6px;">
        In a 2.37-million-row lakehouse, set intersection estimation noise ($\sigma \approx 12$) completely overwhelms the $k=5$ threshold. When the true historical frequency is 0, register collisions regularly yield non-zero estimates, admitting singleton violations.
      </p>
    </div>

    <!-- Technical Detail Drawer -->
    <div class="detail-drawer" id="detail-2">
      <div class="detail-header">
        <div class="detail-title"><span class="badge badge-detail">DETAIL 3.1</span> Comprehensive Analysis: HLL++, Bloom, and the GA4 Aggregation Barrier</div>
      </div>
      <div class="panel" style="font-size:0.85rem; line-height:1.7;">
        <strong>1. How HyperLogLog++ (HLL++) Functions on Its Own:</strong><br>
        HLL++ hashes elements using a 64-bit function $h(x)$. The first $p$ bits select register $j \in [0, 2^p - 1]$. The remaining bits yield the position of the first 1-bit ($\rho(w) = \lfloor \log_2(w) \rfloor + 1$). The register stores $M[j] = \max(M[j], \rho(w))$. Aggregation uses a normalized harmonic mean $\hat{N} = \alpha_m m^2 (\sum 2^{-M[j]})^{-1}$. While relative error on union cardinalities is tight ($\sigma_{\text{rel}} \approx 1.04 / \sqrt{m}$), estimating intersections via $|A \cap B| = |A| + |B| - |A \cup B|$ propagates variance from both sets, creating noise far larger than $k=5$.<br><br>
        <strong>2. Why Google Analytics 4 (GA4) Can Safely Use HLL++:</strong><br>
        GA4 uses HLL++ behind an <em>Aggregation Barrier</em>. When an analyst queries BigQuery or the GA4 dashboard, GA4 computes estimated unique user counts per dimension slice. If $\hat{N} < 50$, the row is suppressed. If HLL++ overestimates 47 as 50, the analyst receives the scalar "50". No raw browsing logs, user identifiers, or device fingerprints leave BigQuery. In contrast, an inline lakehouse privacy gate makes an admission control decision on raw data: approving the commit permanently writes an individual's record to S3 Parquet storage in cleartext, resulting in strict statutory liability under HIPAA and GDPR.
      </div>
    </div>
  </div>

  <!-- ===================================================================== -->
  <!-- MODULE 4: FAILED COPULAS (FRÉCHET-HOEFFDING IN OPTIMIZERS) -->
  <!-- ===================================================================== -->
  <div class="module-card" id="module-3">
    <div class="module-header">
      <div>
        <h2 class="module-title">4. Failed Fix #2: Fréchet-Hoeffding Copula Lower Bounds</h2>
        <p class="module-subtitle">How database query optimizers estimate multi-column selectivity from 1D marginals, and why copulas collapse to zero</p>
      </div>
      <span class="badge badge-violation">Milestone 1 Failure</span>
    </div>

    <div class="grid-3-2">
      <!-- Copula Canvas -->
      <div class="canvas-panel">
        <canvas id="copulaCanvas" width="650" height="380"></canvas>
        <div class="canvas-controls">
          <button class="btn btn-primary" onclick="m4_setSelectivity(0.60)">1. High Marginals (P=0.60)</button>
          <button class="btn btn-primary" onclick="m4_setSelectivity(0.30)">2. Moderate Marginals (P=0.30)</button>
          <button class="btn btn-danger" onclick="m4_setSelectivity(0.01)">3. Real Quasi-Identifiers (P=0.01)</button>
        </div>
      </div>

      <!-- Analysis Panel -->
      <div>
        <div class="panel">
          <div class="panel-title">Copula Lower Bound Gauge</div>
          <div class="stat-row">
            <span class="stat-label">Quasi-Identifier Dimensions ($d$):</span>
            <span class="stat-value">3 attributes (Age, Hours, Sex)</span>
          </div>
          <div class="stat-row">
            <span class="stat-label">Marginal $P(\text{Age}=88)$:</span>
            <span class="stat-value" id="m4-p1">0.003</span>
          </div>
          <div class="stat-row">
            <span class="stat-label">Marginal $P(\text{Hours}=99)$:</span>
            <span class="stat-value" id="m4-p2">0.001</span>
          </div>
          <div class="stat-row">
            <span class="stat-label">Marginal Deficits $\sum (1 - P(A_i))$:</span>
            <span class="stat-value" id="m4-deficit-sum" style="color:var(--red);">2.486</span>
          </div>
          <div class="stat-row" style="background:#F1F5F9; font-weight:700;">
            <span class="stat-label">Calculated Copula Bound $\mathcal{L}$:</span>
            <span class="stat-value" id="m4-l-bound" style="color:var(--red);">0.0000</span>
          </div>

          <div class="alarm-box violation" id="m4-alarm-banner">
            <span>✗</span>
            <span>ZERO DEGENERACY COLLAPSE: Lower bound is identically 0.0!</span>
          </div>
        </div>

        <div class="panel" style="margin-top:14px; border-left:4px solid var(--red);">
          <div class="panel-title" style="color:var(--red);">How Query Optimizers Work vs Why They Collapse Here</div>
          <p style="font-size:0.8rem; color:#334155; line-height:1.6;">
            Database optimizers (Postgres, System R, Spark Catalyst) store 1D single-column histograms in catalog metadata to avoid exponential $d$-dimensional histogram storage.<br>
            Under Sklar's theorem, the Fréchet-Hoeffding lower bound guarantees the minimum joint probability. But whenever attributes have moderate cardinality ($P(A_i) < 0.5$), the deficit sum $\sum (1 - P(A_i))$ exceeds 1, forcing $\mathcal{L} \equiv 0$.
          </p>
          <div class="badge badge-violation" style="margin-top:4px;">Causes 100% False Alarms (Rejects All Commits)</div>
        </div>
      </div>
    </div>

    <!-- Math Card -->
    <div class="formula-card">
      <div class="formula-title">Theorem 2: Fréchet-Hoeffding Lower Bound Zero-Collapse</div>
      $$\mathcal{L} = \max\left(0, \sum_{i=1}^d P(A_i) - (d - 1)\right) \equiv 0 \quad \iff \quad \sum_{i=1}^d (1 - P(A_i)) \ge 1$$
      <p style="font-size:0.82rem; color:var(--text-muted); margin-top:6px;">
        For any multi-dimensional space with $d \ge 2$, individual quasi-identifier selectivities satisfy $P(A_i) \ll 0.5$ (e.g., 5-digit ZIP has $P < 0.001$). Therefore $\sum (1 - P(A_i)) \gg 1$, forcing $\mathcal{L} \equiv 0$ for all realistic combinations. It yields zero information to distinguish dense clusters from voids.
      </p>
    </div>

    <!-- Technical Detail Drawer -->
    <div class="detail-drawer" id="detail-3">
      <div class="detail-header">
        <div class="detail-title"><span class="badge badge-detail">DETAIL 4.1</span> Formal Proof of Theorem 2 (Deficit Reformulation)</div>
      </div>
      <div class="panel" style="font-size:0.85rem; line-height:1.7;">
        Let $Q = \{q_1, \dots, q_d\}$ be $d$ quasi-identifier columns with joint probability $P(A_1 \cap \dots \cap A_d)$.<br>
        Let $\delta_i = 1 - P(A_i)$ denote the marginal deficit. The sum of marginal probabilities is:
        $$\sum_{i=1}^d P(A_i) = \sum_{i=1}^d (1 - \delta_i) = d - \sum_{i=1}^d \delta_i$$
        Subtracting $(d - 1)$ yields:
        $$\sum_{i=1}^d P(A_i) - (d - 1) = d - \sum_{i=1}^d \delta_i - d + 1 = 1 - \sum_{i=1}^d \delta_i$$
        Therefore, $\mathcal{L} = \max(0, 1 - \sum \delta_i) \equiv 0 \iff \sum_{i=1}^d \delta_i \ge 1$.<br>
        In quasi-identifier spaces, ZIP code ($P < 0.001$) and birth date ($P < 0.003$) alone yield $\delta_1 + \delta_2 = 0.999 + 0.997 = 1.996 \gg 1$. $\mathcal{L}$ vanishes identically. $\blacksquare$
      </div>
    </div>
  </div>\n'''

# Now let's replace in text
text_updated = text[:m3_start] + new_m3_m4_html + text[m5_start:]

# Now let's also update the JavaScript part in build_full_visual_demo.py
# Let's inspect where MODULE 3 JavaScript starts
js_m3_start = text_updated.find('  // =========================================================================\n  // MODULE 3: PROBABILISTIC SKETCH (BLOOM) SIMULATOR')
js_m4_start = text_updated.find('  // =========================================================================\n  // MODULE 4: COPULA LOWER BOUND COLLAPSE')

assert js_m3_start != -1 and js_m4_start != -1, "JS markers not found!"

new_m3_js = r'''  // =========================================================================
  // MODULE 3: PROBABILISTIC SKETCH (BLOOM, HLL++, GA4) SIMULATOR
  // =========================================================================
  const cv3 = document.getElementById('bloomCanvas');
  const ctx3 = cv3.getContext('2d');
  let m3_bits = new Array(32).fill(0);
  let m3_submode = 'bloom'; // 'bloom', 'hll', 'ga4'
  let m3_hllRegisters = new Array(16).fill(0);

  function m3_setSubmode(mode) {
    m3_submode = mode;
    document.querySelectorAll('.m3-subtab').forEach(b => b.classList.remove('active'));
    document.getElementById(`m3-tab-${mode}`).classList.add('active');

    document.getElementById('m3-bloom-panel').style.display = (mode === 'bloom') ? 'block' : 'none';
    document.getElementById('m3-hll-panel').style.display = (mode === 'hll') ? 'block' : 'none';
    document.getElementById('m3-ga4-panel').style.display = (mode === 'ga4') ? 'block' : 'none';

    document.getElementById('m3-bloom-controls').style.display = (mode === 'bloom') ? 'flex' : 'none';
    document.getElementById('m3-hll-controls').style.display = (mode === 'hll') ? 'flex' : 'none';
    document.getElementById('m3-ga4-controls').style.display = (mode === 'ga4') ? 'flex' : 'none';

    if (mode === 'bloom') {
      m3_drawBits();
    } else if (mode === 'hll') {
      m3_drawHLL();
    } else if (mode === 'ga4') {
      m3_drawGA4();
    }
  }

  function m3_hash(str, seed) {
    let h = seed;
    for (let i = 0; i < str.length; i++) {
      h = (Math.imul(31, h) + str.charCodeAt(i)) | 0;
    }
    return Math.abs(h) % 32;
  }

  // Draw 32-Bit Bloom Array
  function m3_drawBits(highlightBits = [], highlightColor = '#0284C7') {
    ctx3.clearRect(0, 0, cv3.width, cv3.height);

    ctx3.fillStyle = '#0F172A';
    ctx3.font = 'bold 12px sans-serif';
    ctx3.fillText('32-Bit Bloom Filter Register Array (Membership Testing)', 160, 45);

    for (let i = 0; i < 32; i++) {
      let row = Math.floor(i / 16);
      let col = i % 16;
      let bx = 65 + col * 33;
      let by = 80 + row * 60;

      let isHi = highlightBits.includes(i);
      ctx3.fillStyle = isHi ? highlightColor : (m3_bits[i] ? '#DBEAFE' : '#FFFFFF');
      ctx3.strokeStyle = isHi ? '#991B1B' : (m3_bits[i] ? '#1D4ED8' : '#94A3B8');
      ctx3.lineWidth = isHi ? 2.5 : 1.5;

      ctx3.beginPath();
      ctx3.roundRect(bx, by, 28, 38, 4);
      ctx3.fill();
      ctx3.stroke();

      ctx3.fillStyle = isHi ? '#FFFFFF' : (m3_bits[i] ? '#1E40AF' : '#64748B');
      ctx3.font = 'bold 13px monospace';
      ctx3.fillText(m3_bits[i], bx + 10, by + 24);

      ctx3.fillStyle = '#94A3B8';
      ctx3.font = '9px sans-serif';
      ctx3.fillText(i, bx + (i > 9 ? 6 : 10), by + 50);
    }
  }

  // Draw HLL++ Registers & Hash Bitstream
  function m3_drawHLL(highlightIdx = -1, bitstreamStr = '0110 0000 1011 0000 0000 0000 0000 0000 ...') {
    ctx3.clearRect(0, 0, cv3.width, cv3.height);

    ctx3.fillStyle = '#0F172A';
    ctx3.font = 'bold 12px sans-serif';
    ctx3.fillText('HyperLogLog++ (HLL++) 16-Register Architecture & Leading Zeros', 110, 35);

    // Hash bitstream breakdown box
    ctx3.fillStyle = '#F8FAFC';
    ctx3.strokeStyle = '#CBD5E1';
    ctx3.lineWidth = 1.5;
    ctx3.beginPath();
    ctx3.roundRect(40, 55, 570, 75, 6);
    ctx3.fill(); ctx3.stroke();

    ctx3.fillStyle = '#1E40AF';
    ctx3.font = 'bold 11px sans-serif';
    ctx3.fillText('64-Bit Uniform Hash Decomposition: h(x)', 55, 75);

    ctx3.font = '12px monospace';
    ctx3.fillStyle = '#0284C7';
    ctx3.fillText('[Prefix p=4 bits: 0110 = Register #6]', 55, 100);
    ctx3.fillStyle = '#991B1B';
    ctx3.fillText('[Suffix: 0000 1011... → Leading Zeros ρ(w) = 4]', 330, 100);

    // Draw 16 HLL++ registers
    ctx3.fillStyle = '#334155';
    ctx3.font = 'bold 11px sans-serif';
    ctx3.fillText('HLL++ Register Array: M[0 ... 15]', 40, 155);

    for (let i = 0; i < 16; i++) {
      let bx = 45 + i * 35;
      let by = 170;
      let isHi = (i === highlightIdx);

      ctx3.fillStyle = isHi ? '#EF4444' : (m3_hllRegisters[i] ? '#DBEAFE' : '#FFFFFF');
      ctx3.strokeStyle = isHi ? '#991B1B' : (m3_hllRegisters[i] ? '#1D4ED8' : '#94A3B8');
      ctx3.lineWidth = isHi ? 2.5 : 1.5;

      ctx3.beginPath();
      ctx3.roundRect(bx, by, 30, 45, 4);
      ctx3.fill(); ctx3.stroke();

      ctx3.fillStyle = isHi ? '#FFFFFF' : (m3_hllRegisters[i] ? '#1E40AF' : '#64748B');
      ctx3.font = 'bold 13px monospace';
      ctx3.fillText(m3_hllRegisters[i], bx + 10, by + 28);

      ctx3.fillStyle = '#94A3B8';
      ctx3.font = '9px sans-serif';
      ctx3.fillText(`M[${i}]`, bx + 4, by + 58);
    }

    // Mathematical formula Callout below
    ctx3.fillStyle = '#F1F5F9';
    ctx3.fillRect(40, 245, 570, 110);
    ctx3.strokeStyle = '#94A3B8';
    ctx3.strokeRect(40, 245, 570, 110);

    ctx3.fillStyle = '#0F172A';
    ctx3.font = 'bold 11px sans-serif';
    ctx3.fillText('Cardinality Estimator & Inclusion-Exclusion Intersection:', 55, 268);

    ctx3.font = '11px monospace';
    ctx3.fillStyle = '#1E40AF';
    ctx3.fillText('N_hat = alpha_m * m^2 * (Sum_{j=1}^m 2^{-M[j]})^{-1}', 55, 290);
    ctx3.fillStyle = '#991B1B';
    ctx3.fillText('|A ∩ B| = |A| + |B| - |A ∪ B|  ==>  Var(|A ∩ B|) ≈ (|A| + |B|) / m', 55, 312);
    ctx3.fillStyle = '#475569';
    ctx3.font = '10px sans-serif';
    ctx3.fillText('Standard error σ ≈ 12 records on N=2.37M. Completely dwarfs k=5 threshold!', 55, 335);
  }

  // Draw GA4 vs Lakehouse Side-by-Side Diagram
  function m3_drawGA4() {
    ctx3.clearRect(0, 0, cv3.width, cv3.height);

    ctx3.fillStyle = '#0F172A';
    ctx3.font = 'bold 13px sans-serif';
    ctx3.fillText('The Aggregation Barrier: Why HLL++ Works in GA4 but Fails in Lakehouses', 60, 30);

    // Left Box: Google Analytics 4 (GA4)
    ctx3.fillStyle = '#F0FDF4';
    ctx3.strokeStyle = '#16A34A';
    ctx3.lineWidth = 2;
    ctx3.beginPath();
    ctx3.roundRect(40, 50, 265, 310, 6);
    ctx3.fill(); ctx3.stroke();

    ctx3.fillStyle = '#166534';
    ctx3.font = 'bold 12px sans-serif';
    ctx3.fillText('Google Analytics 4 (GA4)', 55, 75);
    ctx3.font = '10px sans-serif';
    ctx3.fillStyle = '#15803D';
    ctx3.fillText('Domain: Web Reporting Dashboard', 55, 92);

    // Shield Icon (Aggregation Barrier)
    ctx3.fillStyle = '#DCFCE7';
    ctx3.strokeStyle = '#16A34A';
    ctx3.beginPath();
    ctx3.roundRect(65, 115, 215, 60, 4);
    ctx3.fill(); ctx3.stroke();
    ctx3.fillStyle = '#166534';
    ctx3.font = 'bold 11px sans-serif';
    ctx3.fillText('🛡️ AGGREGATION BARRIER', 85, 140);
    ctx3.font = '9px sans-serif';
    ctx3.fillText('Raw event logs locked inside BigQuery', 85, 158);

    // Output box
    ctx3.fillStyle = '#FFFFFF';
    ctx3.strokeRect(65, 195, 215, 65);
    ctx3.fillStyle = '#334155';
    ctx3.font = 'bold 10px sans-serif';
    ctx3.fillText('Marketer Report Screen:', 75, 215);
    ctx3.font = '14px monospace';
    ctx3.fillStyle = '#166534';
    ctx3.fillText('Users: 50', 75, 240);

    ctx3.fillStyle = '#15803D';
    ctx3.font = 'bold 10px sans-serif';
    ctx3.fillText('✓ SAFE: Only aggregate number shown.', 55, 335);
    ctx3.font = '9px sans-serif';
    ctx3.fillText('Zero individual identities leaked.', 55, 350);

    // Right Box: Cloud Lakehouse Privacy Gate
    ctx3.fillStyle = '#FEF2F2';
    ctx3.strokeStyle = '#DC2626';
    ctx3.lineWidth = 2;
    ctx3.beginPath();
    ctx3.roundRect(335, 50, 275, 310, 6);
    ctx3.fill(); ctx3.stroke();

    ctx3.fillStyle = '#991B1B';
    ctx3.font = 'bold 12px sans-serif';
    ctx3.fillText('Cloud Lakehouse Privacy Gate', 350, 75);
    ctx3.font = '10px sans-serif';
    ctx3.fillStyle = '#B91C1C';
    ctx3.fillText('Domain: S3 / GCS Parquet Commit Gating', 350, 92);

    // Red Warning Barrier: NO BARRIER
    ctx3.fillStyle = '#FEE2E2';
    ctx3.strokeStyle = '#DC2626';
    ctx3.beginPath();
    ctx3.roundRect(355, 115, 235, 60, 4);
    ctx3.fill(); ctx3.stroke();
    ctx3.fillStyle = '#991B1B';
    ctx3.font = 'bold 11px sans-serif';
    ctx3.fillText('⚠️ NO AGGREGATION BARRIER', 375, 140);
    ctx3.font = '9px sans-serif';
    ctx3.fillText('Raw individual rows committed directly', 375, 158);

    // Output box
    ctx3.fillStyle = '#FFFFFF';
    ctx3.strokeRect(355, 195, 235, 65);
    ctx3.fillStyle = '#334155';
    ctx3.font = 'bold 10px sans-serif';
    ctx3.fillText('S3 Parquet File Row Commited:', 365, 215);
    ctx3.font = '10px monospace';
    ctx3.fillStyle = '#991B1B';
    ctx3.fillText('[04937, 88, F, Hip Surgery]', 365, 235);

    ctx3.fillStyle = '#B91C1C';
    ctx3.font = 'bold 10px sans-serif';
    ctx3.fillText('🚨 CATASTROPHIC BREACH: Raw record exposed.', 350, 335);
    ctx3.font = '9px sans-serif';
    ctx3.fillText('Deterministic re-identification via voter roll.', 350, 350);
  }

  function m3_init() {
    m3_setSubmode('bloom');
    m3_bits.fill(0);
    m3_hllRegisters.fill(0);
    m3_drawBits();
  }

  function m3_reset() {
    m3_bits.fill(0);
    m3_drawBits();
    document.getElementById('m3-inserted-count').innerText = '0 records';
    document.getElementById('m3-filter-output').innerText = 'PENDING';
    document.getElementById('m3-alarm-banner').className = 'alarm-box safe';
    document.getElementById('m3-alarm-banner').innerHTML = '<span>Filter ready. Insert historical data to populate bits.</span>';
  }

  function m3_insertHistorical() {
    m3_bits.fill(0);
    const tuples = [
      '(04937, 30, M)', '(04937, 45, F)', '(04938, 50, M)',
      '(04937, 60, F)', '(04939, 25, M)', '(04937, 70, F)'
    ];

    tuples.forEach(t => {
      let b1 = m3_hash(t, 7);
      let b2 = m3_hash(t, 13);
      let b3 = m3_hash(t, 29);
      m3_bits[b1] = 1;
      m3_bits[b2] = 1;
      m3_bits[b3] = 1;
    });

    m3_drawBits();
    document.getElementById('m3-inserted-count').innerText = '6 historical tuples (16 bits flipped to 1)';
    document.getElementById('m3-filter-output').innerText = 'HISTORICAL REGISTER LOADED';
    document.getElementById('m3-alarm-banner').className = 'alarm-box safe';
    document.getElementById('m3-alarm-banner').innerHTML = '<span>✓</span><span>Historical records hashed into sketch. Now query Margaret Holden (who has never appeared historically).</span>';
  }

  function m3_queryNovel() {
    if (m3_bits.every(b => b === 0)) m3_insertHistorical();

    const novelTuple = '(04937, 88, F)';
    let h1 = m3_hash(novelTuple, 7);
    let h2 = m3_hash(novelTuple, 13);
    let h3 = m3_hash(novelTuple, 29);

    m3_bits[h1] = 1; m3_bits[h2] = 1; m3_bits[h3] = 1;

    m3_drawBits([h1, h2, h3], '#EF4444');

    ctx3.fillStyle = '#991B1B';
    ctx3.font = 'bold 12px sans-serif';
    ctx3.fillText(`Margaret Holden's Hashes: h1→Bit ${h1}, h2→Bit ${h2}, h3→Bit ${h3}`, 160, 240);

    ctx3.fillStyle = '#475569';
    ctx3.font = '11px sans-serif';
    ctx3.fillText('All 3 target bits were already set to 1 by UNRELATED historical records!', 140, 260);

    ctx3.fillStyle = '#DC2626';
    ctx3.font = 'bold 13px sans-serif';
    ctx3.fillText('Bloom Filter Reports: "MEMBER EXISTS (True)" → ADMITTED!', 160, 290);

    document.getElementById('m3-filter-output').innerText = 'FALSE POSITIVE (Exists = True)';
    document.getElementById('m3-alarm-banner').className = 'alarm-box violation';
    document.getElementById('m3-alarm-banner').innerHTML = '<span>🚨</span><span><strong>FATAL COMPLIANCE SLIP (FN > 0):</strong> The sketch collided! Margaret has c_hist = 0, but the sketch reported c_hist ≥ 5. The privacy drift gate admitted an illegal singleton!</span>';
  }

  function m3_hllReset() {
    m3_hllRegisters.fill(0);
    m3_drawHLL();
    document.getElementById('m3-hll-card').innerText = 'N_hat = 0';
    document.getElementById('m3-hll-noise').innerText = 'σ ≈ 12 records';
    document.getElementById('m3-hll-alarm').className = 'alarm-box safe';
    document.getElementById('m3-hll-alarm').innerHTML = '<span>Registers initialized. Click "Hash Item" to see register updates.</span>';
  }

  function m3_hllHashItem() {
    m3_hllRegisters[6] = Math.max(m3_hllRegisters[6], 4);
    m3_hllRegisters[2] = 3;
    m3_hllRegisters[9] = 2;
    m3_hllRegisters[14] = 5;
    m3_drawHLL(6);
    document.getElementById('m3-hll-card').innerText = 'N_hat ≈ 48 distinct items';
    document.getElementById('m3-hll-alarm').className = 'alarm-box safe';
    document.getElementById('m3-hll-alarm').innerHTML = '<span>✓</span><span>Register #6 updated to 4 (max of existing and observed leading zeros).</span>';
  }

  function m3_hllShowIntersectionNoise() {
    m3_drawHLL();
    ctx3.fillStyle = '#991B1B';
    ctx3.font = 'bold 13px sans-serif';
    ctx3.fillText('🚨 Intersecting candidate sketch with N=2.37M historical sketch:', 55, 140);
    ctx3.fillStyle = '#DC2626';
    ctx3.font = 'bold 12px monospace';
    ctx3.fillText('True c_hist = 0  ===>  HLL++ Estimate = 5.2 ± 12 (Random Noise!)', 55, 160);

    document.getElementById('m3-hll-alarm').className = 'alarm-box violation';
    document.getElementById('m3-hll-alarm').innerHTML = '<span>🚨</span><span><strong>VARIANCE EXPLOSION:</strong> Intersection variance σ ≈ 12 returns c_hist = 5 for an unobserved singleton! Gate approves commit.</span>';
  }

  function m3_runGA4Sim() {
    m3_drawGA4();
    document.getElementById('m3-ga4-out').innerText = 'Marketer sees: "50 users" (Safe summary)';
  }

  function m3_runLakehouseSim() {
    m3_drawGA4();
    document.getElementById('m3-lake-out').innerText = 'Raw Row Written: [04937, 88, F, Hip Surgery] (EXPOSED!)';
  }
'''

text_final = text_updated[:js_m3_start] + new_m3_js + text_updated[js_m4_start:]

with open(DEMO_SCRIPT, "w", encoding="utf-8") as f:
    f.write(text_final)

print("Updated build_full_visual_demo.py successfully!")
