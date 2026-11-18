
  let currentModule = 0;
  const totalModules = 8;

  // The 26 Discrete Presentation States with Scoped Metadata
  const presentationStates = [
    // Module 0: Privacy Drift Genesis (3 states)
    { mod: 0, sub: null, stepInMod: 1, totalInMod: 3, fn: () => m1_reset(), title: '1. Baseline Safe State (k ≥ 5)' },
    { mod: 0, sub: null, stepInMod: 2, totalInMod: 3, fn: () => m1_streamBatch(), title: '2. Ingest Micro-Batch (ΔD)' },
    { mod: 0, sub: null, stepInMod: 3, totalInMod: 3, fn: () => m1_triggerAlarm(), title: '3. Evaluate & Trigger Alarm' },

    // Module 1: Mondrian Invalidation (4 states)
    { mod: 1, sub: null, stepInMod: 1, totalInMod: 4, fn: () => m2_reset(), title: '1. Initial Unpartitioned Data' },
    { mod: 1, sub: null, stepInMod: 2, totalInMod: 4, fn: () => m2_cutAge(), title: '2. Cut 1: Median Age Split' },
    { mod: 1, sub: null, stepInMod: 3, totalInMod: 4, fn: () => m2_cutHours(), title: '3. Cuts 2 & 3: Median Hours' },
    { mod: 1, sub: null, stepInMod: 4, totalInMod: 4, fn: () => m2_streamAppend(), title: '4. Ingest Streaming Appends' },

    // Module 2: Failed Sketches & GA4 (8 states)
    // 3A: Bloom Filter (3 steps)
    { mod: 2, sub: 'bloom', stepInMod: 1, totalInMod: 3, fn: () => m3_reset(), title: '3A.1. Empty 32-Bit Register Array' },
    { mod: 2, sub: 'bloom', stepInMod: 2, totalInMod: 3, fn: () => m3_insertHistorical(), title: '3A.2. Insert Historical Records' },
    { mod: 2, sub: 'bloom', stepInMod: 3, totalInMod: 3, fn: () => m3_queryNovel(), title: '3A.3. Query Margaret (COLLISION!)' },
    // 3B: HLL++ (3 steps)
    { mod: 2, sub: 'hll', stepInMod: 1, totalInMod: 3, fn: () => m3_hllReset(), title: '3B.1. HLL++ 16 Registers' },
    { mod: 2, sub: 'hll', stepInMod: 2, totalInMod: 3, fn: () => m3_hllHashItem(), title: '3B.2. 64-Bit Hash & Leading Zeros ρ' },
    { mod: 2, sub: 'hll', stepInMod: 3, totalInMod: 3, fn: () => m3_hllShowIntersectionNoise(), title: '3B.3. Intersection Noise (σ ≈ 12)' },
    // 3C: GA4 vs Lakehouse (2 steps)
    { mod: 2, sub: 'ga4', stepInMod: 1, totalInMod: 2, fn: () => m3_runGA4Sim(), title: '3C.1. GA4: Aggregation Shield Absorbs Error (Safe)' },
    { mod: 2, sub: 'ga4', stepInMod: 2, totalInMod: 2, fn: () => m3_runLakehouseSim(), title: '3C.2. Lakehouse: Zero Barrier Exposes Row (Breach)' },

    // Module 3: Copula Collapse (3 states)
    { mod: 3, sub: null, stepInMod: 1, totalInMod: 3, fn: () => m4_setSelectivity(0.60), title: '1. High Marginals (P=0.60)' },
    { mod: 3, sub: null, stepInMod: 2, totalInMod: 3, fn: () => m4_setSelectivity(0.30), title: '2. Moderate Marginals (P=0.30)' },
    { mod: 3, sub: null, stepInMod: 3, totalInMod: 3, fn: () => m4_setSelectivity(0.01), title: '3. Real Quasi-Identifiers (Collapse!)' },

    // Module 4: Z-Order Curves (3 states)
    { mod: 4, sub: null, stepInMod: 1, totalInMod: 3, fn: () => m5_reset(), title: '1. 2D Morton Z-Curve & File Intervals' },
    { mod: 4, sub: null, stepInMod: 2, totalInMod: 3, fn: () => m5_testVoidOutlier(), title: '2. Test Void Gap Point' },
    { mod: 4, sub: null, stepInMod: 3, totalInMod: 3, fn: () => m5_testCartesianSpoof(), title: '3. Test Cartesian Spoof Point' },

    // Module 5: Hybrid Spatial-Trie Gate (3 states)
    { mod: 5, sub: null, stepInMod: 1, totalInMod: 3, fn: () => m6_evalSafe(), title: '1. Evaluate Common Record' },
    { mod: 5, sub: null, stepInMod: 2, totalInMod: 3, fn: () => m6_evalOutOfDomain(), title: '2. Evaluate Out-of-Domain Outlier' },
    { mod: 5, sub: null, stepInMod: 3, totalInMod: 3, fn: () => m6_evalMargaret(), title: '3. Evaluate Margaret Holden' },

        // Module 6: Benchmarks (3 states)
    { mod: 6, sub: null, stepInMod: 1, totalInMod: 3, fn: () => m7_state1(), title: '1. FTS Baseline' },
    { mod: 6, sub: null, stepInMod: 2, totalInMod: 3, fn: () => m7_state2(), title: '2. Hybrid Speed' },
    { mod: 6, sub: null, stepInMod: 3, totalInMod: 3, fn: () => m7_state3(), title: '3. I/O & Accuracy' },

    // Module 7: Closing Takeaways (1 state)
    { mod: 7, sub: null, stepInMod: 1, totalInMod: 1, fn: () => {}, title: '1. The Three Design Mandates Fulfilled' }
  ];

  let currentStateIndex = 0;
  const totalStates = presentationStates.length;

  function updateStateUI() {
    const st = presentationStates[currentStateIndex];

    // Update header badge with semantic progress
    if (st.mod === 2 && st.sub) {
      const subLabel = (st.sub === 'bloom') ? 'Bloom' : (st.sub === 'hll') ? 'HLL++' : 'GA4';
      document.getElementById('globalStateBadge').innerText = `Module 3 of 8 (${subLabel}) · Step ${st.stepInMod} of ${st.totalInMod}`;
    } else if (st.mod === 6) {
      document.getElementById('globalStateBadge').innerText = `Module 7 of 8 · Benchmarks`;
    } else if (st.mod === 7) {
      document.getElementById('globalStateBadge').innerText = `Module 8 of 8 · Summary`;
    } else {
      document.getElementById('globalStateBadge').innerText = `Module ${st.mod + 1} of 8 · Step ${st.stepInMod} of ${st.totalInMod}`;
    }

    // Update module tabs if module changed
    if (currentModule !== st.mod) {
      document.querySelectorAll('.module-card').forEach(c => c.classList.remove('active'));
      document.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));

      currentModule = st.mod;
      const activeCard = document.getElementById(`module-${st.mod}`);
      if (activeCard) activeCard.classList.add('active');

      const tabs = document.querySelectorAll('.tab-btn');
      if (tabs[st.mod]) tabs[st.mod].classList.add('active');
    }

    // Update submode if applicable (Module 2)
    if (st.mod === 2 && st.sub) {
      m3_setSubmode(st.sub, false);
    }

    // Update state stepper pills
    document.querySelectorAll('.step-item').forEach(el => {
      el.classList.remove('active', 'done');
    });

    for (let i = 0; i < totalStates; i++) {
      const pill = document.getElementById(`pill-${i}`);
      if (!pill) continue;
      if (i < currentStateIndex) {
        pill.classList.add('done');
      } else if (i === currentStateIndex) {
        pill.classList.add('active');
      }
    }

    // Execute state function
    if (typeof st.fn === 'function') {
      st.fn();
    }
  }

  let activeAnimationId = null;
  function cancelAllAnimations() {
    if (activeAnimationId) {
      cancelAnimationFrame(activeAnimationId);
      activeAnimationId = null;
    }
    if (m1_animFrame) {
      cancelAnimationFrame(m1_animFrame);
      m1_animFrame = null;
    }
  }

  function jumpToState(idx) {
    if (idx < 0 || idx >= totalStates) return;
    cancelAllAnimations();
    currentStateIndex = idx;
    updateStateUI();
  }

  function nextState() {
    if (currentStateIndex < totalStates - 1) {
      jumpToState(currentStateIndex + 1);
    }
  }

  function prevState() {
    if (currentStateIndex > 0) {
      jumpToState(currentStateIndex - 1);
    }
  }

  function goToModule(modIdx) {
    const targetState = presentationStates.findIndex(s => s.mod === modIdx);
    if (targetState !== -1) {
      jumpToState(targetState);
    }
  }

  function toggleDetail() {
    const mod = document.getElementById(`module-${currentModule}`);
    if (!mod) return;
    const drawer = mod.querySelector('.detail-drawer');
    const formula = mod.querySelector('.formula-card');
    if (drawer) drawer.style.display = drawer.style.display === 'block' ? 'none' : 'block';
    if (formula) formula.style.display = formula.style.display === 'block' ? 'none' : 'block';
  }

  function toggleFullscreen() {
    if (!document.fullscreenElement) {
      document.documentElement.requestFullscreen();
    } else {
      if (document.exitFullscreen) document.exitFullscreen();
    }
  }

  // Keyboard Navigation: Right Arrow / Space / PageDown advances state; Left Arrow / PageUp steps back
  window.addEventListener('keydown', (e) => {
    if (e.key === 'ArrowRight' || e.key === ' ' || e.key === 'PageDown') {
      e.preventDefault();
      nextState();
    } else if (e.key === 'ArrowLeft' || e.key === 'PageUp') {
      e.preventDefault();
      prevState();
    } else if (e.key === 'd' || e.key === 'D') {
      toggleDetail();
    }
  });

  // =========================================================================
  // MODULE 1: PRIVACY DRIFT GENESIS LIVE CANVAS
  // =========================================================================
  const cv1 = document.getElementById('driftCanvas');
  const ctx1 = cv1.getContext('2d');

  let m1_state = 'baseline';
  let m1_animFrame = null;
  let m1_pulseRadius = 0;

  function m1_scaleX(age) { return 60 + ((age - 18) / (90 - 18)) * 530; }
  function m1_scaleY(hrs) { return 340 - (hrs / 100) * 280; }

  const histClusters = [
    { cx: 32, cy: 40, rx: 5, ry: 4, n: 25, label: 'Cluster A: Young Metro (k=25)' },
    { cx: 52, cy: 42, rx: 4, ry: 4, n: 18, label: 'Cluster B: Mid-Career (k=18)' },
    { cx: 68, cy: 22, rx: 4, ry: 3, n: 12, label: 'Cluster C: Part-Time Seniors (k=12)' }
  ];

  function m1_drawAxes() {
    ctx1.clearRect(0, 0, cv1.width, cv1.height);

    ctx1.strokeStyle = '#94A3B8';
    ctx1.lineWidth = 1.5;
    ctx1.beginPath();
    ctx1.moveTo(60, 40);
    ctx1.lineTo(60, 340);
    ctx1.lineTo(610, 340);
    ctx1.stroke();

    ctx1.fillStyle = '#475569';
    ctx1.font = '11px sans-serif';
    ctx1.fillText('Age (Quasi-Identifier 1) →', 280, 370);
    
    ctx1.save();
    ctx1.translate(20, 200);
    ctx1.rotate(-Math.PI / 2);
    ctx1.fillText('Hours Worked / Week (Quasi-Identifier 2) →', -100, 0);
    ctx1.restore();

    [20, 40, 60, 80].forEach(a => {
      let x = m1_scaleX(a);
      ctx1.fillText(a + 'y', x - 8, 355);
      ctx1.beginPath(); ctx1.moveTo(x, 340); ctx1.lineTo(x, 345); ctx1.stroke();
    });
    [20, 40, 60, 80, 100].forEach(h => {
      let y = m1_scaleY(h);
      ctx1.fillText(h + 'h', 30, y + 4);
      ctx1.beginPath(); ctx1.moveTo(55, y); ctx1.lineTo(60, y); ctx1.stroke();
    });
  }

  function m1_drawHistorical() {
    histClusters.forEach(cl => {
      let px = m1_scaleX(cl.cx);
      let py = m1_scaleY(cl.cy);
      let prx = (cl.rx / 72) * 530;
      let pry = (cl.ry / 100) * 280;

      ctx1.fillStyle = 'rgba(34, 197, 94, 0.12)';
      ctx1.strokeStyle = '#22C55E';
      ctx1.lineWidth = 1.5;
      ctx1.beginPath();
      ctx1.ellipse(px, py, prx + 12, pry + 12, 0, 0, Math.PI * 2);
      ctx1.fill();
      ctx1.stroke();

      ctx1.fillStyle = '#1D4ED8';
      for (let i = 0; i < cl.n; i++) {
        let ang = (i / cl.n) * Math.PI * 2;
        let r = (i % 2 === 0 ? 0.6 : 0.9);
        let dotX = px + Math.cos(ang) * prx * r;
        let dotY = py + Math.sin(ang) * pry * r;
        ctx1.beginPath();
        ctx1.arc(dotX, dotY, 3.5, 0, Math.PI * 2);
        ctx1.fill();
      }

      ctx1.fillStyle = '#15803D';
      ctx1.font = 'bold 10px sans-serif';
      ctx1.fillText(`k = ${cl.n} ≥ 5`, px - 25, py - pry - 16);
    });
  }

  function m1_init() {
    if (m1_animFrame) cancelAnimationFrame(m1_animFrame);
    m1_state = 'baseline';
    m1_drawAxes();
    m1_drawHistorical();
    document.getElementById('m1-status-badge').className = 'badge badge-safe';
    document.getElementById('m1-status-badge').innerText = 'k = 5 Compliant';
    document.getElementById('m1-batch-label').innerText = 'Baseline Snapshot v0';
    document.getElementById('m1-hist-rows').innerText = '55 records';
    document.getElementById('m1-batch-rows').innerText = '0 records';
    document.getElementById('m1-c-hist').innerText = '0';
    document.getElementById('m1-c-new').innerText = '0';
    document.getElementById('m1-c-total').innerText = '0 (k=5 required)';
    document.getElementById('m1-alarm-banner').className = 'alarm-box safe';
    document.getElementById('m1-alarm-banner').innerHTML = '<span>✓</span><span>Historical corpus is 5-anonymous. Every individual blends into ≥ 5 peers.</span>';
  }

  function m1_reset() { m1_init(); }

  function m1_streamBatch() {
    cancelAllAnimations();
    m1_state = 'streamed';
    let startTime = performance.now();
    const duration = 400;

    let p1x = m1_scaleX(31), p1y = m1_scaleY(40);
    let p2x = m1_scaleX(50), p2y = m1_scaleY(40);
    let p3x = m1_scaleX(88), p3y = m1_scaleY(99);

    function animateBatch(now) {
      if (m1_state !== 'streamed') return;
      let t = Math.min(1, (now - startTime) / duration);
      let ease = 1 - Math.pow(1 - t, 3);

      m1_drawAxes();
      m1_drawHistorical();

      // Points swoop in smoothly from top-right offset
      let cur1x = p1x + (1 - ease) * 35, cur1y = p1y - (1 - ease) * 35;
      let cur2x = p2x + (1 - ease) * 35, cur2y = p2y - (1 - ease) * 35;
      let cur3x = p3x + (1 - ease) * 45, cur3y = p3y - (1 - ease) * 45;

      ctx1.fillStyle = '#D97706';
      ctx1.beginPath(); ctx1.arc(cur1x, cur1y, 6, 0, Math.PI * 2); ctx1.fill();
      ctx1.strokeStyle = '#FFFFFF'; ctx1.lineWidth = 1.5; ctx1.stroke();
      if (t > 0.5) ctx1.fillText('+1 (c_total=26)', p1x + 10, p1y);

      ctx1.fillStyle = '#D97706';
      ctx1.beginPath(); ctx1.arc(cur2x, cur2y, 6, 0, Math.PI * 2); ctx1.fill();
      ctx1.strokeStyle = '#FFFFFF'; ctx1.lineWidth = 1.5; ctx1.stroke();
      if (t > 0.5) ctx1.fillText('+1 (c_total=19)', p2x + 10, p2y);

      ctx1.fillStyle = '#EF4444';
      ctx1.beginPath(); ctx1.arc(cur3x, cur3y, 7, 0, Math.PI * 2); ctx1.fill();
      ctx1.strokeStyle = '#FFFFFF'; ctx1.lineWidth = 2; ctx1.stroke();

      if (t > 0.6) {
        ctx1.fillStyle = '#991B1B';
        ctx1.font = 'bold 11px sans-serif';
        ctx1.fillText('Margaret (Age 88, Hours 99)', p3x - 160, p3y - 12);
        ctx1.font = '10px sans-serif';
        ctx1.fillText('c_new = 1 (c_hist = 0)', p3x - 110, p3y + 4);
      }

      if (t > 0.7) {
        let rippleR = (t - 0.7) / 0.3 * 20;
        ctx1.strokeStyle = `rgba(239, 68, 68, ${1 - (t - 0.7) / 0.3})`;
        ctx1.lineWidth = 1.5;
        ctx1.beginPath(); ctx1.arc(p3x, p3y, 7 + rippleR, 0, Math.PI * 2); ctx1.stroke();
      }

      if (t < 1) {
        m1_animFrame = requestAnimationFrame(animateBatch);
      }
    }
    m1_animFrame = requestAnimationFrame(animateBatch);

    document.getElementById('m1-status-badge').className = 'badge badge-warn';
    document.getElementById('m1-status-badge').innerText = 'Uncommitted Batch Pending';
    document.getElementById('m1-batch-label').innerText = 'Incoming Micro-Batch ΔD';
    document.getElementById('m1-batch-rows').innerText = '3 records';
    document.getElementById('m1-c-hist').innerText = '0';
    document.getElementById('m1-c-new').innerText = '1';
    document.getElementById('m1-c-total').innerText = '1 (Violates k=5!)';
    document.getElementById('m1-alarm-banner').className = 'alarm-box warn';
    document.getElementById('m1-alarm-banner').innerHTML = '<span>⚠</span><span>Micro-batch arrived. Evaluating candidate equivalence classes against historical table...</span>';
  }

  function m1_triggerAlarm() {
    cancelAllAnimations();
    m1_state = 'alarm';

    document.getElementById('m1-status-badge').className = 'badge badge-violation';
    document.getElementById('m1-status-badge').innerText = 'PRIVACY DRIFT BLOCKED';
    document.getElementById('m1-alarm-banner').className = 'alarm-box violation';
    document.getElementById('m1-alarm-banner').innerHTML = '<span>🚨</span><span><strong>PRIVACY DRIFT DETECTED:</strong> Margaret Holden forms an exposed singleton (k=1). Commit blocked with HTTP 400 Bad Request!</span>';

    let p3x = m1_scaleX(88); let p3y = m1_scaleY(99);
    function animatePulse() {
      if (m1_state !== 'alarm') return;
      m1_drawAxes();
      m1_drawHistorical();

      let p1x = m1_scaleX(31); let p1y = m1_scaleY(40);
      ctx1.fillStyle = '#22C55E';
      ctx1.beginPath(); ctx1.arc(p1x, p1y, 6, 0, Math.PI * 2); ctx1.fill();

      let p2x = m1_scaleX(50); let p2y = m1_scaleY(40);
      ctx1.fillStyle = '#22C55E';
      ctx1.beginPath(); ctx1.arc(p2x, p2y, 6, 0, Math.PI * 2); ctx1.fill();

      m1_pulseRadius = (m1_pulseRadius + 0.45) % 28;
      
      // Outer sonar ring
      ctx1.strokeStyle = `rgba(239, 68, 68, ${1 - m1_pulseRadius / 28})`;
      ctx1.lineWidth = 2.5;
      ctx1.beginPath();
      ctx1.arc(p3x, p3y, 7 + m1_pulseRadius, 0, Math.PI * 2);
      ctx1.stroke();

      // Secondary inner ring
      let innerR = (m1_pulseRadius + 14) % 28;
      ctx1.strokeStyle = `rgba(239, 68, 68, ${0.7 * (1 - innerR / 28)})`;
      ctx1.lineWidth = 1.5;
      ctx1.beginPath();
      ctx1.arc(p3x, p3y, 7 + innerR, 0, Math.PI * 2);
      ctx1.stroke();

      ctx1.fillStyle = '#EF4444';
      ctx1.beginPath(); ctx1.arc(p3x, p3y, 7, 0, Math.PI * 2); ctx1.fill();
      ctx1.strokeStyle = '#FFFFFF'; ctx1.lineWidth = 2; ctx1.stroke();

      ctx1.fillStyle = '#991B1B';
      ctx1.font = 'bold 11px sans-serif';
      ctx1.fillText('🚨 PRIVACY DRIFT (k=1 < 5)', p3x - 170, p3y - 12);
      ctx1.font = '10px sans-serif';
      ctx1.fillText('BLOCKED: 0 Parquet Files Read', p3x - 155, p3y + 4);

      m1_animFrame = requestAnimationFrame(animatePulse);
    }
    animatePulse();
  }

  // =========================================================================
  // MODULE 2: MONDRIAN PARTITIONING CANVAS
  // =========================================================================
  const cv2 = document.getElementById('mondrianCanvas');
  const ctx2 = cv2.getContext('2d');

  function m2_drawCanvas() {
    ctx2.clearRect(0, 0, cv2.width, cv2.height);

    ctx2.strokeStyle = '#334155';
    ctx2.lineWidth = 2;
    ctx2.strokeRect(60, 40, 530, 300);

    ctx2.fillStyle = '#475569';
    ctx2.font = '11px sans-serif';
    ctx2.fillText('Age (Dimension 1) →', 280, 365);
    ctx2.save();
    ctx2.translate(25, 210);
    ctx2.rotate(-Math.PI / 2);
    ctx2.fillText('Hours / Week (Dimension 2) →', -80, 0);
    ctx2.restore();

    ctx2.fillStyle = '#475569';
    histClusters.forEach(cl => {
      let px = m1_scaleX(cl.cx);
      let py = m1_scaleY(cl.cy);
      let prx = (cl.rx / 72) * 530;
      let pry = (cl.ry / 100) * 280;
      for (let i = 0; i < cl.n; i++) {
        let ang = (i / cl.n) * Math.PI * 2;
        let r = (i % 2 === 0 ? 0.6 : 0.9);
        ctx2.beginPath();
        ctx2.arc(px + Math.cos(ang) * prx * r, py + Math.sin(ang) * pry * r, 3, 0, Math.PI * 2);
        ctx2.fill();
      }
    });
  }

  function m2_init() {
    m2_drawCanvas();
    document.getElementById('m2-splits-count').innerText = '0 cuts';
    document.getElementById('m2-boxes-count').innerText = '1 cell (55 points)';
    document.getElementById('m2-min-points').innerText = '55 (k ≥ 5)';
    document.getElementById('m2-cost-label').innerText = 'O(1)';
    document.getElementById('m2-alarm-banner').className = 'alarm-box safe';
    document.getElementById('m2-alarm-banner').innerHTML = '<span>✓</span><span>Static dataset initialized. Advance step to perform Cut 1.</span>';
  }

  function m2_reset() { m2_init(); }

  function m2_cutAge() {
    cancelAllAnimations();
    let cutX = m1_scaleX(45);
    let startTime = performance.now();
    const duration = 350;

    function animCut(now) {
      let t = Math.min(1, (now - startTime) / duration);
      let ease = 1 - Math.pow(1 - t, 3);
      let curY = 40 + ease * (340 - 40);

      m2_drawCanvas();

      // Animated slicing cut line
      ctx2.strokeStyle = '#2563EB';
      ctx2.lineWidth = 2.5;
      ctx2.setLineDash([5, 5]);
      ctx2.beginPath();
      ctx2.moveTo(cutX, 40);
      ctx2.lineTo(cutX, curY);
      ctx2.stroke();
      ctx2.setLineDash([]);

      // Cutter laser head
      if (t < 1) {
        ctx2.fillStyle = '#3B82F6';
        ctx2.beginPath(); ctx2.arc(cutX, curY, 4, 0, Math.PI * 2); ctx2.fill();
      }

      ctx2.fillStyle = '#1E40AF';
      ctx2.font = 'bold 11px sans-serif';
      ctx2.fillText('Cut 1: Median Age = 45', cutX + 8, 60);

      if (t < 1) {
        activeAnimationId = requestAnimationFrame(animCut);
      }
    }
    activeAnimationId = requestAnimationFrame(animCut);

    document.getElementById('m2-splits-count').innerText = '1 vertical cut';
    document.getElementById('m2-boxes-count').innerText = '2 cells (Left: 25, Right: 30)';
    document.getElementById('m2-min-points').innerText = '25 (k ≥ 5)';
  }

  function m2_cutHours() {
    cancelAllAnimations();
    let cutX = m1_scaleX(45);
    let cutY1 = m1_scaleY(38);
    let cutY2 = m1_scaleY(35);
    let startTime = performance.now();
    const duration = 350;

    function animHoriz(now) {
      let t = Math.min(1, (now - startTime) / duration);
      let ease = 1 - Math.pow(1 - t, 3);

      m2_drawCanvas();

      // Vertical cut
      ctx2.strokeStyle = '#2563EB';
      ctx2.lineWidth = 2.5;
      ctx2.setLineDash([5, 5]);
      ctx2.beginPath(); ctx2.moveTo(cutX, 40); ctx2.lineTo(cutX, 340); ctx2.stroke();
      ctx2.setLineDash([]);

      // Horizontal cuts slicing
      let curX1 = 60 + ease * (cutX - 60);
      let curX2 = cutX + ease * (590 - cutX);

      ctx2.strokeStyle = '#059669';
      ctx2.lineWidth = 2.5;
      ctx2.setLineDash([5, 5]);
      ctx2.beginPath(); ctx2.moveTo(60, cutY1); ctx2.lineTo(curX1, cutY1); ctx2.stroke();
      ctx2.beginPath(); ctx2.moveTo(cutX, cutY2); ctx2.lineTo(curX2, cutY2); ctx2.stroke();
      ctx2.setLineDash([]);

      // Fill boxes with alpha increasing with t
      ctx2.fillStyle = `rgba(5, 150, 105, ${0.08 * ease})`;
      ctx2.fillRect(60, 40, cutX - 60, cutY1 - 40);
      ctx2.fillRect(60, cutY1, cutX - 60, 340 - cutY1);
      ctx2.fillRect(cutX, 40, 590 - cutX, cutY2 - 40);
      ctx2.fillRect(cutX, cutY2, 590 - cutX, 340 - cutY2);

      if (t > 0.6) {
        ctx2.fillStyle = '#065F46';
        ctx2.font = 'bold 11px sans-serif';
        ctx2.fillText('Box A: n=25 ≥ 5', 80, 80);
        ctx2.fillText('Box B: n=18 ≥ 5', cutX + 20, 80);
        ctx2.fillText('Box C: n=12 ≥ 5', cutX + 20, cutY2 + 40);
      }

      if (t < 1) {
        activeAnimationId = requestAnimationFrame(animHoriz);
      }
    }
    activeAnimationId = requestAnimationFrame(animHoriz);

    document.getElementById('m2-splits-count').innerText = '3 cuts (1 vert, 2 horiz)';
    document.getElementById('m2-boxes-count').innerText = '4 bounding boxes (All n ≥ 5)';
    document.getElementById('m2-min-points').innerText = '12 (Compliant!)';
    document.getElementById('m2-alarm-banner').className = 'alarm-box safe';
    document.getElementById('m2-alarm-banner').innerHTML = '<span>✓</span><span>Mondrian complete! Every bounding box contains at least k=5 historical records.</span>';
  }

  function m2_streamAppend() {
    cancelAllAnimations();
    let p3x = m1_scaleX(88);
    let p3y = m1_scaleY(99);
    let startTime = performance.now();
    const duration = 400;

    function m2_drawStaticCuts() {
      m2_drawCanvas();
      let cutX = m1_scaleX(45);
      let cutY1 = m1_scaleY(38);
      let cutY2 = m1_scaleY(35);
      ctx2.strokeStyle = '#2563EB'; ctx2.lineWidth = 2.5; ctx2.beginPath(); ctx2.moveTo(cutX, 40); ctx2.lineTo(cutX, 340); ctx2.stroke();
      ctx2.strokeStyle = '#059669'; ctx2.beginPath(); ctx2.moveTo(60, cutY1); ctx2.lineTo(cutX, cutY1); ctx2.stroke();
      ctx2.beginPath(); ctx2.moveTo(cutX, cutY2); ctx2.lineTo(590, cutY2); ctx2.stroke();
      ctx2.fillStyle = 'rgba(5, 150, 105, 0.08)';
      ctx2.fillRect(60, 40, cutX - 60, cutY1 - 40); ctx2.fillRect(60, cutY1, cutX - 60, 340 - cutY1);
      ctx2.fillRect(cutX, 40, 590 - cutX, cutY2 - 40); ctx2.fillRect(cutX, cutY2, 590 - cutX, 340 - cutY2);
      ctx2.fillStyle = '#065F46'; ctx2.font = 'bold 11px sans-serif';
      ctx2.fillText('Box A: n=25 ≥ 5', 80, 80); ctx2.fillText('Box B: n=18 ≥ 5', cutX + 20, 80); ctx2.fillText('Box C: n=12 ≥ 5', cutX + 20, cutY2 + 40);
    }
    function animOutlier(now) {
      let t = Math.min(1, (now - startTime) / duration);
      let ease = 1 - Math.pow(1 - t, 3);

      m2_drawStaticCuts();

      let curX = p3x + (1 - ease) * 50;
      let curY = p3y - (1 - ease) * 50;

      ctx2.fillStyle = '#EF4444';
      ctx2.beginPath(); ctx2.arc(curX, curY, 7, 0, Math.PI * 2); ctx2.fill();
      ctx2.strokeStyle = '#FFFFFF'; ctx2.lineWidth = 2; ctx2.stroke();

      if (t > 0.6) {
        ctx2.fillStyle = '#991B1B';
        ctx2.font = 'bold 11px sans-serif';
        ctx2.fillText('Streaming Outlier (Age 88, Hours 99)', p3x - 220, p3y - 10);
        ctx2.fillText('Cell count: n = 1 (VIOLATES k=5)', p3x - 180, p3y + 6);
      }

      if (t > 0.7) {
        let rippleR = (t - 0.7) / 0.3 * 20;
        ctx2.strokeStyle = `rgba(239, 68, 68, ${1 - (t - 0.7) / 0.3})`;
        ctx2.lineWidth = 2;
        ctx2.beginPath(); ctx2.arc(p3x, p3y, 7 + rippleR, 0, Math.PI * 2); ctx2.stroke();
      }

      if (t < 1) {
        activeAnimationId = requestAnimationFrame(animOutlier);
      }
    }
    activeAnimationId = requestAnimationFrame(animOutlier);

    document.getElementById('m2-boxes-count').innerText = '5 cells (Outlier forms cell with n=1!)';
    document.getElementById('m2-min-points').innerText = '1 (VIOLATION)';
    document.getElementById('m2-cost-label').innerText = 'O(N log N) Full Table Scan';
    document.getElementById('m2-alarm-banner').className = 'alarm-box violation';
    document.getElementById('m2-alarm-banner').innerHTML = '<span>🚨</span><span><strong>MONDRIAN BROKEN BY STREAMING:</strong> To re-partition, all historical Parquet files must be re-read and sorted. Static kd-trees fail on append streams!</span>';
  }

  // =========================================================================
  // MODULE 3: PROBABILISTIC SKETCH (BLOOM, HLL++, GA4) SIMULATOR
  // =========================================================================
  const cv3 = document.getElementById('bloomCanvas');
  const ctx3 = cv3.getContext('2d');
  let m3_bits = new Array(32).fill(0);
  let m3_submode = 'bloom';
  let m3_hllRegisters = new Array(16).fill(0);

  function m3_setSubmode(mode, triggerState = true) {
    m3_submode = mode;
    document.querySelectorAll('.m3-subtab').forEach(b => {
      b.classList.remove('active', 'btn-primary');
    });
    const tabEl = document.getElementById(`m3-tab-${mode}`);
    if (tabEl) {
      tabEl.classList.add('active', 'btn-primary');
    }

    // Scoped visibility of panels
    document.getElementById('m3-bloom-panel').style.display = (mode === 'bloom') ? 'block' : 'none';
    document.getElementById('m3-hll-panel').style.display = (mode === 'hll') ? 'block' : 'none';
    document.getElementById('m3-ga4-panel').style.display = (mode === 'ga4') ? 'block' : 'none';

    // Scoped visibility of stepper pills for Module 3
    document.querySelectorAll('.m3-pill-group').forEach(el => el.style.display = 'none');
    document.querySelectorAll(`.m3-pill-${mode}`).forEach(el => el.style.display = 'flex');

    if (triggerState) {
      if (mode === 'bloom') jumpToState(7);
      else if (mode === 'hll') jumpToState(10);
      else if (mode === 'ga4') jumpToState(13);
    }
  }

  function m3_hash(str, seed) {
    let h = seed;
    for (let i = 0; i < str.length; i++) {
      h = (Math.imul(31, h) + str.charCodeAt(i)) | 0;
    }
    return Math.abs(h) % 32;
  }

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

  function m3_drawHLL(highlightIdx = -1) {
    ctx3.clearRect(0, 0, cv3.width, cv3.height);

    ctx3.fillStyle = '#0F172A';
    ctx3.font = 'bold 12px sans-serif';
    ctx3.fillText('HyperLogLog++ (HLL++) 16-Register Architecture & Leading Zeros', 110, 35);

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

  let m3_ga4CurrentStep = 'ga4';

  function m3_roundRect(ctx, x, y, w, h, r) {
    if (ctx.roundRect) {
      ctx.beginPath();
      ctx.roundRect(x, y, w, h, r);
    } else {
      let rad = (typeof r === 'number') ? r : (Array.isArray(r) ? r[0] : 4);
      ctx.beginPath();
      ctx.moveTo(x + rad, y);
      ctx.lineTo(x + w - rad, y);
      ctx.quadraticCurveTo(x + w, y, x + w, y + rad);
      ctx.lineTo(x + w, y + h - rad);
      ctx.quadraticCurveTo(x + w, y + h, x + w - rad, y + h);
      ctx.lineTo(x + rad, y + h);
      ctx.quadraticCurveTo(x, y + h, x, y + h - rad);
      ctx.lineTo(x, y + rad);
      ctx.quadraticCurveTo(x, y, x + rad, y);
      ctx.closePath();
    }
  }

  function m3_drawGA4(step = m3_ga4CurrentStep) {
    m3_ga4CurrentStep = step;
    ctx3.clearRect(0, 0, cv3.width, cv3.height);

    if (step === 'ga4') {
      // Step 1: GA4 active, Lakehouse ghosted preview
      ctx3.fillStyle = '#0F172A';
      ctx3.font = 'bold 13px sans-serif';
      ctx3.fillText('Step 1: Google Analytics 4 (GA4) — The Aggregation Barrier in Action', 20, 24);

      // LEFT BOX: GA4 (ACTIVE & SAFE)
      ctx3.fillStyle = '#F0FDF4';
      ctx3.strokeStyle = '#16A34A';
      ctx3.lineWidth = 2.5;
      ctx3.setLineDash([]);
      m3_roundRect(ctx3, 20, 36, 295, 334, 6);
      ctx3.fill(); ctx3.stroke();

      // Top Header Banner
      ctx3.fillStyle = '#DCFCE7';
      m3_roundRect(ctx3, 20, 36, 295, 42, [6, 6, 0, 0]);
      ctx3.fill();
      ctx3.strokeStyle = '#86EFAC';
      ctx3.lineWidth = 1;
      ctx3.beginPath();
      ctx3.moveTo(20, 78); ctx3.lineTo(315, 78); ctx3.stroke();

      ctx3.fillStyle = '#166534';
      ctx3.font = 'bold 12.5px sans-serif';
      ctx3.fillText('Google Analytics 4 (GA4)', 30, 56);
      ctx3.font = '9.5px sans-serif';
      ctx3.fillStyle = '#15803D';
      ctx3.fillText('Domain: Web Reporting Dashboard (Metrics)', 30, 70);

      // Active Badge
      ctx3.fillStyle = '#16A34A';
      m3_roundRect(ctx3, 240, 46, 65, 20, 4);
      ctx3.fill();
      ctx3.fillStyle = '#FFFFFF';
      ctx3.font = 'bold 10px sans-serif';
      ctx3.fillText('ACTIVE', 252, 60);

      // Card 1: Internal Processing & HLL++ Query
      ctx3.fillStyle = '#FFFFFF';
      ctx3.strokeStyle = '#BBF7D0';
      ctx3.lineWidth = 1;
      m3_roundRect(ctx3, 28, 88, 279, 62, 4);
      ctx3.fill(); ctx3.stroke();

      ctx3.fillStyle = '#334155';
      ctx3.font = 'bold 10px sans-serif';
      ctx3.fillText('1. Internal Cardinality Query:', 38, 104);
      ctx3.font = '9.5px sans-serif';
      ctx3.fillStyle = '#475569';
      ctx3.fillText('Query: Distinct Users in São Paulo', 38, 120);
      ctx3.fillStyle = '#166534';
      ctx3.font = 'bold 10.5px monospace';
      ctx3.fillText('True: 47  |  HLL++ Est: 50 (+3 error)', 38, 138);

      // Card 2: Hard Aggregation Barrier (Shield)
      ctx3.fillStyle = '#166534';
      ctx3.strokeStyle = '#15803D';
      ctx3.lineWidth = 1.5;
      m3_roundRect(ctx3, 28, 158, 279, 58, 4);
      ctx3.fill(); ctx3.stroke();

      ctx3.fillStyle = '#FFFFFF';
      ctx3.font = 'bold 11px sans-serif';
      ctx3.fillText('🛡️ HARD AGGREGATION BARRIER', 38, 178);
      ctx3.font = '9.5px sans-serif';
      ctx3.fillStyle = '#DCFCE7';
      ctx3.fillText('Raw event logs (IP, cookie, timestamp) LOCKED', 38, 194);
      ctx3.font = 'bold 9px sans-serif';
      ctx3.fillStyle = '#86EFAC';
      ctx3.fillText('NO INDIVIDUAL ROW IS EVER EXPORTED', 38, 208);

      // Card 3: Marketer UI
      ctx3.fillStyle = '#FFFFFF';
      ctx3.strokeStyle = '#16A34A';
      ctx3.lineWidth = 1.5;
      m3_roundRect(ctx3, 28, 224, 279, 64, 4);
      ctx3.fill(); ctx3.stroke();

      ctx3.fillStyle = '#334155';
      ctx3.font = 'bold 10px sans-serif';
      ctx3.fillText('2. Marketer Reporting UI Display:', 38, 242);
      ctx3.fillStyle = '#166534';
      ctx3.font = 'bold 18px monospace';
      ctx3.fillText('Users: 50', 38, 266);
      ctx3.fillStyle = '#15803D';
      ctx3.font = '8.5px sans-serif';
      ctx3.fillText('+3 sketch error is harmless macro KPI variance.', 38, 280);

      // Safe Banner at Bottom
      ctx3.fillStyle = '#DCFCE7';
      ctx3.strokeStyle = '#22C55E';
      ctx3.lineWidth = 1;
      m3_roundRect(ctx3, 28, 296, 279, 64, 4);
      ctx3.fill(); ctx3.stroke();

      ctx3.fillStyle = '#166534';
      ctx3.font = 'bold 10.5px sans-serif';
      ctx3.fillText('✓ ZERO PRIVACY RISK (0.00% LEAK)', 38, 316);
      ctx3.font = '9px sans-serif';
      ctx3.fillStyle = '#15803D';
      ctx3.fillText('Zero individual records leave BigQuery storage.', 38, 332);
      ctx3.fillText('The aggregation shield absorbs sketch estimation error.', 38, 348);


      // RIGHT BOX: LAKEHOUSE (STEP 2 PREVIEW)
      ctx3.fillStyle = 'rgba(248, 250, 252, 0.7)';
      ctx3.strokeStyle = '#CBD5E1';
      ctx3.lineWidth = 1.5;
      ctx3.setLineDash([5, 5]);
      m3_roundRect(ctx3, 335, 36, 295, 334, 6);
      ctx3.fill(); ctx3.stroke();
      ctx3.setLineDash([]);

      // Header Banner
      ctx3.fillStyle = 'rgba(241, 245, 249, 0.85)';
      m3_roundRect(ctx3, 335, 36, 295, 42, [6, 6, 0, 0]);
      ctx3.fill();

      ctx3.fillStyle = '#64748B';
      ctx3.font = 'bold 12px sans-serif';
      ctx3.fillText('Cloud Lakehouse (Step 2 Preview)', 347, 56);
      ctx3.font = '9.5px sans-serif';
      ctx3.fillStyle = '#94A3B8';
      ctx3.fillText('Domain: S3 Parquet File Ingestion Gating', 347, 70);

      // Preview Callout Box
      ctx3.fillStyle = 'rgba(255, 255, 255, 0.85)';
      ctx3.strokeStyle = '#CBD5E1';
      ctx3.lineWidth = 1;
      ctx3.setLineDash([4, 4]);
      m3_roundRect(ctx3, 345, 96, 275, 175, 4);
      ctx3.fill(); ctx3.stroke();
      ctx3.setLineDash([]);

      ctx3.fillStyle = '#475569';
      ctx3.font = 'bold 11px sans-serif';
      ctx3.fillText('STEP 2 CONTRAST:', 360, 122);
      ctx3.font = '10px sans-serif';
      ctx3.fillStyle = '#64748B';
      ctx3.fillText('What happens when the EXACT SAME', 360, 145);
      ctx3.fillText('HLL++ estimation error (+5) occurs with', 360, 162);
      ctx3.fillStyle = '#DC2626';
      ctx3.font = 'bold 10.5px sans-serif';
      ctx3.fillText('NO AGGREGATION BARRIER?', 360, 180);

      // Call to Action Box
      ctx3.fillStyle = '#EFF6FF';
      ctx3.strokeStyle = '#3B82F6';
      ctx3.lineWidth = 1.5;
      m3_roundRect(ctx3, 355, 205, 255, 52, 4);
      ctx3.fill(); ctx3.stroke();

      ctx3.fillStyle = '#1D4ED8';
      ctx3.font = 'bold 11px sans-serif';
      ctx3.fillText('➔ Advance to Step 2 (or press →)', 368, 226);
      ctx3.font = '9.5px sans-serif';
      ctx3.fillStyle = '#2563EB';
      ctx3.fillText('See the Cleartext S3 Row Breach unfold.', 368, 244);

      // Preview Footer
      ctx3.fillStyle = '#64748B';
      ctx3.font = 'bold 9.5px sans-serif';
      ctx3.fillText('Lakehouse stores INDIVIDUAL ROWS directly.', 350, 315);
      ctx3.font = '9px sans-serif';
      ctx3.fillStyle = '#94A3B8';
      ctx3.fillText('There is no barrier to absorb sketch noise.', 350, 335);

    } else {
      // Step 2: Lakehouse active breach, GA4 quiet comparison reference
      ctx3.fillStyle = '#0F172A';
      ctx3.font = 'bold 13px sans-serif';
      ctx3.fillText('Step 2: Cloud Lakehouse — The Exact Same Error Triggers a Data Breach', 20, 24);

      // LEFT BOX: GA4 (QUIET REFERENCE)
      ctx3.fillStyle = 'rgba(240, 253, 244, 0.45)';
      ctx3.strokeStyle = '#86EFAC';
      ctx3.lineWidth = 1;
      ctx3.setLineDash([]);
      m3_roundRect(ctx3, 20, 36, 295, 334, 6);
      ctx3.fill(); ctx3.stroke();

      // Top Header Banner
      ctx3.fillStyle = 'rgba(220, 252, 231, 0.5)';
      m3_roundRect(ctx3, 20, 36, 295, 42, [6, 6, 0, 0]);
      ctx3.fill();
      ctx3.strokeStyle = '#BBF7D0';
      ctx3.lineWidth = 1;
      ctx3.beginPath();
      ctx3.moveTo(20, 78); ctx3.lineTo(315, 78); ctx3.stroke();

      ctx3.fillStyle = '#166534';
      ctx3.font = 'bold 12px sans-serif';
      ctx3.fillText('GA4 Reference (Protected)', 30, 56);
      ctx3.font = '9.5px sans-serif';
      ctx3.fillStyle = '#15803D';
      ctx3.fillText('Output: Scalar Metric Only ("Users: 50")', 30, 70);

      // Reference Card 1: Review
      ctx3.fillStyle = '#FFFFFF';
      ctx3.strokeStyle = '#DCFCE7';
      ctx3.lineWidth = 1;
      m3_roundRect(ctx3, 28, 88, 279, 74, 4);
      ctx3.fill(); ctx3.stroke();

      ctx3.fillStyle = '#334155';
      ctx3.font = 'bold 10px sans-serif';
      ctx3.fillText('Step 1 Review: Why GA4 is Safe', 38, 104);
      ctx3.font = '9px sans-serif';
      ctx3.fillStyle = '#475569';
      ctx3.fillText('• True: 47  |  Estimate: 50 (+3 error)', 38, 120);
      ctx3.fillText('• 🛡️ Hard Aggregation Barrier holds raw logs', 38, 135);
      ctx3.fillStyle = '#166534';
      ctx3.font = 'bold 9px sans-serif';
      ctx3.fillText('• Result: 0 individual records exposed', 38, 151);

      // Reference Card 2: Asymmetry Insight
      ctx3.fillStyle = '#F8FAFC';
      ctx3.strokeStyle = '#E2E8F0';
      ctx3.lineWidth = 1;
      m3_roundRect(ctx3, 28, 172, 279, 188, 4);
      ctx3.fill(); ctx3.stroke();

      ctx3.fillStyle = '#0F172A';
      ctx3.font = 'bold 10px sans-serif';
      ctx3.fillText('THE EXPOSURE ASYMMETRY:', 38, 194);
      ctx3.font = '9.5px sans-serif';
      ctx3.fillStyle = '#334155';
      ctx3.fillText('In GA4, HLL++ outputs a NUMBER.', 38, 214);
      ctx3.fillText('An error of +3 shifts a dashboard KPI.', 38, 232);
      ctx3.fillStyle = '#166534';
      ctx3.font = 'bold 9.5px sans-serif';
      ctx3.fillText('It NEVER exposes an individual row.', 38, 252);

      ctx3.fillStyle = '#991B1B';
      ctx3.font = 'bold 10px sans-serif';
      ctx3.fillText('In Lakehouse on the right ➔', 38, 282);
      ctx3.font = '9.5px sans-serif';
      ctx3.fillStyle = '#B91C1C';
      ctx3.fillText('The gate stores a CLEARTEXT ROW.', 38, 302);
      ctx3.fillText('The exact same error admits Margaret', 38, 322);
      ctx3.fillText('into S3 storage in plain cleartext!', 38, 340);


      // RIGHT BOX: LAKEHOUSE (ACTIVE BREACH ALERT)
      ctx3.fillStyle = '#FEF2F2';
      ctx3.strokeStyle = '#DC2626';
      ctx3.lineWidth = 2.5;
      ctx3.setLineDash([]);
      m3_roundRect(ctx3, 335, 36, 295, 334, 6);
      ctx3.fill(); ctx3.stroke();

      // Top Header Banner
      ctx3.fillStyle = '#FEE2E2';
      m3_roundRect(ctx3, 335, 36, 295, 42, [6, 6, 0, 0]);
      ctx3.fill();
      ctx3.strokeStyle = '#FCA5A5';
      ctx3.lineWidth = 1;
      ctx3.beginPath();
      ctx3.moveTo(335, 78); ctx3.lineTo(630, 78); ctx3.stroke();

      ctx3.fillStyle = '#991B1B';
      ctx3.font = 'bold 12.5px sans-serif';
      ctx3.fillText('Cloud Lakehouse Commit Gate', 347, 56);
      ctx3.font = '9.5px sans-serif';
      ctx3.fillStyle = '#B91C1C';
      ctx3.fillText('Domain: S3 Parquet File Commit Pipeline', 347, 70);

      // Breach Badge
      ctx3.fillStyle = '#DC2626';
      m3_roundRect(ctx3, 555, 46, 65, 20, 4);
      ctx3.fill();
      ctx3.fillStyle = '#FFFFFF';
      ctx3.font = 'bold 10px sans-serif';
      ctx3.fillText('BREACH', 563, 60);

      // Card 1: Candidate Record & Gate Noise
      ctx3.fillStyle = '#FFFFFF';
      ctx3.strokeStyle = '#FCA5A5';
      ctx3.lineWidth = 1;
      m3_roundRect(ctx3, 343, 88, 279, 62, 4);
      ctx3.fill(); ctx3.stroke();

      ctx3.fillStyle = '#991B1B';
      ctx3.font = 'bold 10px sans-serif';
      ctx3.fillText('1. Candidate: Margaret Holden (88y, F, 99h)', 353, 104);
      ctx3.font = '9px monospace';
      ctx3.fillStyle = '#B91C1C';
      ctx3.fillText('True c_hist = 0  |  HLL++ Noise = 5', 353, 120);
      ctx3.font = 'bold 9.5px sans-serif';
      ctx3.fillStyle = '#DC2626';
      ctx3.fillText('Gate: 5 + 1 = 6 ≥ 5  ➔  APPROVED!', 353, 138);

      // Card 2: The Critical Structural Flaw (Missing Barrier)
      ctx3.fillStyle = '#7F1D1D';
      ctx3.strokeStyle = '#991B1B';
      ctx3.lineWidth = 1.5;
      m3_roundRect(ctx3, 343, 158, 279, 52, 4);
      ctx3.fill(); ctx3.stroke();

      ctx3.fillStyle = '#FFFFFF';
      ctx3.font = 'bold 11px sans-serif';
      ctx3.fillText('💥 NO AGGREGATION BARRIER EXISTS!', 353, 176);
      ctx3.font = '9px sans-serif';
      ctx3.fillStyle = '#FECACA';
      ctx3.fillText('Cleartext Parquet row committed to S3:', 353, 192);
      ctx3.font = 'bold 8.5px monospace';
      ctx3.fillStyle = '#FFFFFF';
      ctx3.fillText('[ZIP 04937, 88y, F, Hours 99, Hip Surgery]', 353, 204);

      // Card 3: Linkage Attack Box
      ctx3.fillStyle = '#FFFFFF';
      ctx3.strokeStyle = '#DC2626';
      ctx3.lineWidth = 1.5;
      m3_roundRect(ctx3, 343, 218, 279, 72, 4);
      ctx3.fill(); ctx3.stroke();

      ctx3.fillStyle = '#991B1B';
      ctx3.font = 'bold 9.5px sans-serif';
      ctx3.fillText('2. Deterministic Voter Roll Linkage Attack:', 353, 234);
      ctx3.font = '9px monospace';
      ctx3.fillStyle = '#7F1D1D';
      ctx3.fillText('S3 Row: [04937, 88, F] ⋈ Voter Roll', 353, 250);
      ctx3.font = '8.5px sans-serif';
      ctx3.fillStyle = '#475569';
      ctx3.fillText('Only 1 voter matches: Margaret Holden', 353, 265);
      ctx3.fillStyle = '#DC2626';
      ctx3.font = 'bold 9.5px sans-serif';
      ctx3.fillText('➔ 100% EXPOSURE OF MEDICAL RECORD', 353, 281);

      // Breach Banner at Bottom
      ctx3.fillStyle = '#FEE2E2';
      ctx3.strokeStyle = '#DC2626';
      ctx3.lineWidth = 1.5;
      m3_roundRect(ctx3, 343, 298, 279, 62, 4);
      ctx3.fill(); ctx3.stroke();

      ctx3.fillStyle = '#991B1B';
      ctx3.font = 'bold 10.5px sans-serif';
      ctx3.fillText('🚨 STATUTORY HIPAA / GDPR BREACH (FN > 0)', 353, 316);
      ctx3.font = '8.5px sans-serif';
      ctx3.fillStyle = '#7F1D1D';
      ctx3.fillText('An unmasked singleton was permanently committed.', 353, 332);
      ctx3.font = 'bold 8.5px sans-serif';
      ctx3.fillText('Probabilistic sketches CANNOT gate row admission!', 353, 348);
    }
  }

  function m3_init() {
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
    document.getElementById('m3-alarm-banner').innerHTML = '<span>Filter ready. Click "Insert Historical Bits" to populate sketch.</span>';
  }

  function m3_insertHistorical() {
    cancelAllAnimations();
    m3_bits.fill(0);
    const tuples = [
      '(04937, 30, M)', '(04937, 45, F)', '(04938, 50, M)',
      '(04937, 60, F)', '(04939, 25, M)', '(04937, 70, F)'
    ];

    let bitsToFlip = [];
    tuples.forEach(t => {
      bitsToFlip.push(m3_hash(t, 7));
      bitsToFlip.push(m3_hash(t, 13));
      bitsToFlip.push(m3_hash(t, 29));
    });
    bitsToFlip = [...new Set(bitsToFlip)];

    let startTime = performance.now();
    const duration = 450;

    function animCascade(now) {
      let t = Math.min(1, (now - startTime) / duration);
      let count = Math.floor(t * bitsToFlip.length);

      m3_bits.fill(0);
      for (let i = 0; i < count; i++) {
        m3_bits[bitsToFlip[i]] = 1;
      }
      let activeBit = (count < bitsToFlip.length) ? [bitsToFlip[count]] : [];
      m3_drawBits(activeBit, '#3B82F6');

      if (t < 1) {
        activeAnimationId = requestAnimationFrame(animCascade);
      } else {
        bitsToFlip.forEach(b => m3_bits[b] = 1);
        m3_drawBits();
      }
    }
    activeAnimationId = requestAnimationFrame(animCascade);

    document.getElementById('m3-inserted-count').innerText = '6 historical tuples (16 bits flipped to 1)';
    document.getElementById('m3-filter-output').innerText = 'HISTORICAL REGISTER LOADED';
    document.getElementById('m3-alarm-banner').className = 'alarm-box safe';
    document.getElementById('m3-alarm-banner').innerHTML = '<span>✓</span><span>Historical records hashed into sketch. Advance to Step 3 to query Margaret Holden.</span>';
  }

  function m3_queryNovel() {
    cancelAllAnimations();
    let startTime = performance.now();
    const duration = 1500;
    
    // Hash outputs for Margaret
    const targetBits = [4, 11, 22];

    function animBloomHit(now) {
      let t = Math.min(1, (now - startTime) / duration);
      
      // Draw base
      m3_drawBits(targetBits, '#EF4444');
      
      ctx3.save();
      // Draw query
      ctx3.fillStyle = '#991B1B';
      ctx3.font = 'bold 13px sans-serif';
      ctx3.fillText('Querying: Margaret Holden (Age 88, Hours 99)', 160, 290);
      
      // Draw lines to bits
      ctx3.strokeStyle = 'rgba(239, 68, 68, ' + (t) + ')';
      ctx3.lineWidth = 2;
      ctx3.setLineDash([5, 5]);
      
      targetBits.forEach((bit, idx) => {
        let row = Math.floor(bit / 16);
        let col = bit % 16;
        let bx = 65 + col * 33 + 14;
        let by = 80 + row * 60 + 38;
        
        ctx3.beginPath();
        ctx3.moveTo(160 + idx*50, 275);
        ctx3.lineTo(bx, by + (t * 10)); // simple line up
        ctx3.stroke();
      });
      ctx3.setLineDash([]);
      
      if (t > 0.6) {
        ctx3.fillStyle = '#DC2626';
        ctx3.fillRect(150, 310, 350, 40);
        ctx3.fillStyle = '#FFFFFF';
        ctx3.font = 'bold 12px sans-serif';
        ctx3.fillText('Bit 4=1, Bit 11=1, Bit 22=1  ->  ALL BITS ALREADY SET!', 160, 335);
      }
      ctx3.restore();
      
      if (t < 1) {
        activeAnimationId = requestAnimationFrame(animBloomHit);
      }
    }
    activeAnimationId = requestAnimationFrame(animBloomHit);

    let alEl = document.getElementById('m3-alarm-banner');
    if (alEl) {
      alEl.className = 'alarm-box violation';
      alEl.innerHTML = '<span>🚨</span><span><strong>FATAL COMPLIANCE SLIP (FN > 0):</strong> The sketch collided! Margaret has c_hist = 0, but all her hash bits were already set by other people!</span>';
    }
  }

  function m3_hllReset() {
    cancelAllAnimations();
    m3_hllRegisters.fill(0);
    m3_drawHLL();
    document.getElementById('m3-hll-card').innerText = 'N_hat = 0';
    document.getElementById('m3-hll-noise').innerText = 'σ ≈ 12 records';
    document.getElementById('m3-hll-alarm').className = 'alarm-box safe';
    document.getElementById('m3-hll-alarm').innerHTML = '<span>Registers initialized. Advance to Step 2 to see hash bitstream breakdown.</span>';
  }

  function m3_hllHashItem() {
    cancelAllAnimations();
    m3_hllRegisters[2] = 3;
    m3_hllRegisters[9] = 2;
    m3_hllRegisters[14] = 5;

    let startTime = performance.now();
    const duration = 350;

    function animReg(now) {
      let t = Math.min(1, (now - startTime) / duration);
      let curVal = Math.min(4, Math.floor(t * 5));
      m3_hllRegisters[6] = curVal;
      m3_drawHLL(6);

      if (t < 1) {
        activeAnimationId = requestAnimationFrame(animReg);
      } else {
        m3_hllRegisters[6] = 4;
        m3_drawHLL(6);
      }
    }
    activeAnimationId = requestAnimationFrame(animReg);

    document.getElementById('m3-hll-card').innerText = 'N_hat ≈ 48 distinct items';
    document.getElementById('m3-hll-alarm').className = 'alarm-box safe';
    document.getElementById('m3-hll-alarm').innerHTML = '<span>✓</span><span>Register #6 updated to 4 (max of existing and observed leading zeros).</span>';
  }

  function m3_hllShowIntersectionNoise() {
    cancelAllAnimations();
    let startTime = performance.now();
    const duration = 2000;

    function animNoise(now) {
      let t = Math.min(1, (now - startTime) / duration);
      let ease = 1 - Math.pow(1 - t, 3);
      m3_drawHLL(-1);

      ctx3.save();
      ctx3.translate(0, 180);
      
      // Draw bell curves
      let drawGaussian = (cx, cy, sigma, scale, color, fillColor, progress) => {
        ctx3.beginPath();
        for (let x = -100; x <= 100; x += 2) {
          let y = Math.exp(-(x * x) / (2 * sigma * sigma)) * scale;
          if (x === -100) ctx3.moveTo(cx + x, cy - y * progress);
          else ctx3.lineTo(cx + x, cy - y * progress);
        }
        ctx3.strokeStyle = color;
        ctx3.lineWidth = 2;
        ctx3.stroke();
        
        ctx3.lineTo(cx + 100, cy);
        ctx3.lineTo(cx - 100, cy);
        ctx3.fillStyle = fillColor;
        ctx3.fill();
      };

      // Base line
      ctx3.strokeStyle = '#94A3B8';
      ctx3.lineWidth = 1;
      ctx3.beginPath(); ctx3.moveTo(50, 130); ctx3.lineTo(600, 130); ctx3.stroke();
      
      // True Count = 0 (Singleton)
      drawGaussian(250, 130, 30, 60, '#16A34A', 'rgba(34, 197, 94, 0.2)', ease);
      ctx3.fillStyle = '#15803D'; ctx3.font = 'bold 11px sans-serif'; ctx3.fillText('True c_hist = 0', 215, 145);
      
      // Threshold = 5
      drawGaussian(280, 130, 30, 60, '#EF4444', 'rgba(239, 68, 68, 0.2)', ease);
      ctx3.fillStyle = '#991B1B'; ctx3.font = 'bold 11px sans-serif'; ctx3.fillText('Threshold k=5', 265, 160);

      if (t > 0.5) {
        ctx3.fillStyle = '#DC2626';
        ctx3.font = 'bold 12px sans-serif';
        ctx3.fillText('MASSIVE OVERLAP (σ ≈ 12)', 200, 50);
        ctx3.font = '10px sans-serif';
        ctx3.fillText('Estimate is indistinguishable from 0 or 5', 180, 65);
      }

      ctx3.restore();

      if (t < 1) {
        activeAnimationId = requestAnimationFrame(animNoise);
      }
    }
    activeAnimationId = requestAnimationFrame(animNoise);

    let alEl = document.getElementById('m3-hll-alarm');
    if (alEl) {
      alEl.className = 'alarm-box violation';
      alEl.innerHTML = '<span>🚨</span><span><strong>VARIANCE EXPLOSION:</strong> Intersection variance σ ≈ 12 completely smears the k=5 threshold. Gate approves an unobserved singleton!</span>';
    }
  }

  function m3_runGA4Sim() {
    m3_drawGA4('ga4');
    const titleEl = document.getElementById('m3-ga4-panel-title');
    const badgeEl = document.getElementById('m3-ga4-badge');
    const sysEl = document.getElementById('m3-ga4-sys');
    const modelEl = document.getElementById('m3-ga4-model');
    const subjEl = document.getElementById('m3-ga4-subject');
    const noiseEl = document.getElementById('m3-ga4-noise');
    const delivEl = document.getElementById('m3-ga4-delivered');
    const riskRowEl = document.getElementById('m3-ga4-risk-row');
    const riskEl = document.getElementById('m3-ga4-risk');
    const alarmEl = document.getElementById('m3-ga4-alarm');
    const alarmTxtEl = document.getElementById('m3-ga4-alarm-text');

    if (titleEl) titleEl.innerText = 'Step 1: GA4 Reporting Scenario';
    if (badgeEl) { badgeEl.className = 'badge badge-safe'; badgeEl.innerText = 'SAFE (Barrier Active)'; }
    if (sysEl) sysEl.innerText = 'Google Analytics 4 (Web Dashboard)';
    if (modelEl) { modelEl.style.color = 'var(--green)'; modelEl.innerText = 'HARD AGGREGATION BARRIER'; }
    if (subjEl) subjEl.innerText = 'São Paulo Visitor Traffic (True N = 47)';
    if (noiseEl) noiseEl.innerText = 'Estimate: 50 (+3 sketch noise)';
    if (delivEl) { delivEl.style.color = 'var(--green)'; delivEl.innerText = 'Scalar Summary: "Users: 50"'; }
    if (riskRowEl) riskRowEl.style.background = '#DCFCE7';
    if (riskEl) { riskEl.style.color = 'var(--green)'; riskEl.innerText = '0.00% (Raw logs sealed in BigQuery)'; }
    if (alarmEl) { alarmEl.className = 'alarm-box safe'; }
    if (alarmTxtEl) alarmTxtEl.innerHTML = '<strong>AGGREGATION BARRIER ABSORBS ERROR:</strong> In GA4, the +3 estimation error only alters an aggregate KPI on a dashboard. Marketers never see raw visitor logs. The barrier completely neutralizes sketch estimation noise.';
  }

  function m3_runLakehouseSim() {
    m3_drawGA4('lakehouse');
    const titleEl = document.getElementById('m3-ga4-panel-title');
    const badgeEl = document.getElementById('m3-ga4-badge');
    const sysEl = document.getElementById('m3-ga4-sys');
    const modelEl = document.getElementById('m3-ga4-model');
    const subjEl = document.getElementById('m3-ga4-subject');
    const noiseEl = document.getElementById('m3-ga4-noise');
    const delivEl = document.getElementById('m3-ga4-delivered');
    const riskRowEl = document.getElementById('m3-ga4-risk-row');
    const riskEl = document.getElementById('m3-ga4-risk');
    const alarmEl = document.getElementById('m3-ga4-alarm');
    const alarmTxtEl = document.getElementById('m3-ga4-alarm-text');

    if (titleEl) titleEl.innerText = 'Step 2: Lakehouse Gating Scenario';
    if (badgeEl) { badgeEl.className = 'badge badge-violation'; badgeEl.innerText = 'BREACH (Row Committed)'; }
    if (sysEl) sysEl.innerText = 'Cloud Lakehouse Ingestion Gate';
    if (modelEl) { modelEl.style.color = 'var(--red)'; modelEl.innerText = 'NO AGGREGATION BARRIER'; }
    if (subjEl) subjEl.innerText = 'Margaret Holden (88y, F, 99h) — True c_hist = 0';
    if (noiseEl) noiseEl.innerText = 'Estimate: c_hist = 5 (+5 sketch noise)';
    if (delivEl) { delivEl.style.color = 'var(--red)'; delivEl.innerText = 'Raw Parquet Row on S3: [04937, 88, F, Hip Surgery]'; }
    if (riskRowEl) riskRowEl.style.background = '#FEE2E2';
    if (riskEl) { riskEl.style.color = 'var(--red)'; riskEl.innerText = '100.00% (Deterministic Linkage)'; }
    if (alarmEl) { alarmEl.className = 'alarm-box violation'; }
    if (alarmTxtEl) alarmTxtEl.innerHTML = "<strong>WHY HLL++ FAILS IN LAKEHOUSES:</strong> Unlike GA4, there is no aggregation barrier. The gate decides whether Margaret's raw medical record is saved to immutable S3 storage. The exact same estimation error (+5) admits an illegal singleton, triggering a statutory HIPAA breach (FN > 0).";
  }

  // =========================================================================
  // MODULE 4: COPULA LOWER BOUND COLLAPSE
  // =========================================================================
  const cv4 = document.getElementById('copulaCanvas');
  const ctx4 = cv4.getContext('2d');
  let m4_currentP = 0.60;

  function m4_draw(p) {
    ctx4.clearRect(0, 0, cv4.width, cv4.height);

    let d1 = 1 - p;
    let d2 = 1 - p;
    let d3 = 1 - (p * 2); // just an arbitrary 3rd deficit based on p
    let sumDeficit = d1 + d2 + d3;
    let l_bound = Math.max(0, 1 - sumDeficit);

    // Title
    ctx4.fillStyle = '#0F172A';
    ctx4.font = 'bold 13px sans-serif';
    ctx4.fillText("Sklar's Theorem Joint Lower Bound vs Cumulative Deficits", 125, 30);

    ctx4.fillStyle = '#475569';
    ctx4.font = 'bold 11px sans-serif';
    ctx4.fillText("Joint Probability Mass Space [0, 1]", 75, 62);

    // Box Outline
    ctx4.strokeStyle = '#334155';
    ctx4.lineWidth = 1.5;
    ctx4.strokeRect(60, 72, 260, 220);

    // Draw the deficits crushing the space
    ctx4.save();
    ctx4.beginPath();
    ctx4.rect(60, 72, 260, 220);
    ctx4.clip();

    let curY = 72;
    // Deficit 1 (Red)
    let h1 = d1 * 220;
    ctx4.fillStyle = 'rgba(239, 68, 68, 0.7)'; // red-500
    ctx4.fillRect(60, curY, 260, h1);
    if (h1 > 10) { ctx4.fillStyle = '#7F1D1D'; ctx4.font = '10px sans-serif'; ctx4.fillText("Deficit 1 (Age)", 65, curY + 12); }
    curY += h1;

    // Deficit 2 (Orange)
    let h2 = d2 * 220;
    ctx4.fillStyle = 'rgba(249, 115, 22, 0.7)'; // orange-500
    ctx4.fillRect(60, curY, 260, h2);
    if (h2 > 10) { ctx4.fillStyle = '#7C2D12'; ctx4.font = '10px sans-serif'; ctx4.fillText("Deficit 2 (ZIP)", 65, curY + 12); }
    curY += h2;

    // Deficit 3 (Amber)
    let h3 = d3 * 220;
    ctx4.fillStyle = 'rgba(245, 158, 11, 0.7)'; // amber-500
    ctx4.fillRect(60, curY, 260, h3);
    if (h3 > 10) { ctx4.fillStyle = '#78350F'; ctx4.font = '10px sans-serif'; ctx4.fillText("Deficit 3 (Hours)", 65, curY + 12); }
    curY += h3;

    // The remaining space (if any) is the green lower bound
    if (l_bound > 0) {
      let greenH = l_bound * 220;
      ctx4.fillStyle = 'rgba(34, 197, 94, 0.9)'; // green-500
      ctx4.fillRect(60, 292 - greenH, 260, greenH);
      
      ctx4.strokeStyle = '#166534';
      ctx4.lineWidth = 2;
      ctx4.beginPath(); ctx4.moveTo(60, 292 - greenH); ctx4.lineTo(320, 292 - greenH); ctx4.stroke();
    }

    ctx4.restore(); // remove clip

    // Overlay text badge
    if (l_bound > 0) {
      ctx4.fillStyle = '#FFFFFF';
      ctx4.strokeStyle = '#15803D';
      ctx4.lineWidth = 1.5;
      ctx4.beginPath(); ctx4.roundRect(85, 155, 210, 48, 6);
      ctx4.fill(); ctx4.stroke();

      ctx4.fillStyle = '#166534';
      ctx4.font = 'bold 13px sans-serif';
      ctx4.fillText(`Bound L = ${l_bound.toFixed(4)}`, 115, 178);
      ctx4.fillStyle = '#15803D';
      ctx4.font = '10px sans-serif';
      ctx4.fillText("Admissible joint probability mass", 105, 193);
    } else {
      ctx4.fillStyle = '#FEF2F2';
      ctx4.strokeStyle = '#EF4444';
      ctx4.lineWidth = 2;
      ctx4.beginPath(); ctx4.roundRect(75, 148, 230, 64, 8);
      ctx4.fill(); ctx4.stroke();

      ctx4.fillStyle = '#991B1B';
      ctx4.font = 'bold 13px sans-serif';
      ctx4.fillText("COLLAPSED: L ≡ 0.000", 112, 172);
      ctx4.fillStyle = '#DC2626';
      ctx4.font = 'bold 10px sans-serif';
      ctx4.fillText(`Deficit Σ(1-P) = ${sumDeficit.toFixed(2)} ≥ 1.0!`, 112, 189);
      ctx4.fillStyle = '#7F1D1D';
      ctx4.font = '10px sans-serif';
      ctx4.fillText("Zero discriminative power (100% False Rejection)", 82, 203);
    }

    // Dial (unchanged)
le and Labels
    ctx4.fillStyle = '#0F172A';
    ctx4.font = 'bold 11px sans-serif';
    ctx4.fillText("Cumulative Deficit Dial (Threshold = 1.0)", 370, 70);

    ctx4.fillStyle = '#166534';
    ctx4.font = 'bold 9px sans-serif';
    ctx4.fillText("0.0 (Safe)", 375, 195);

    ctx4.fillStyle = '#991B1B';
    ctx4.font = 'bold 9px sans-serif';
    ctx4.fillText("1.0 (Threshold)", 425, 95);
    ctx4.fillText("3.0 (Max Deficit)", 535, 195);

    // Deficit status pill below dial
    ctx4.fillStyle = (sumDeficit >= 1.0) ? '#FEF2F2' : '#DCFCE7';
    ctx4.strokeStyle = (sumDeficit >= 1.0) ? '#DC2626' : '#16A34A';
    ctx4.lineWidth = 1.5;
    ctx4.beginPath();
    ctx4.roundRect(375, 235, 210, 36, 6);
    ctx4.fill(); ctx4.stroke();

    ctx4.fillStyle = (sumDeficit >= 1.0) ? '#991B1B' : '#14532D';
    ctx4.font = 'bold 11px sans-serif';
    if (sumDeficit >= 1.0) {
      ctx4.fillText(`Σ(1 - P) = ${sumDeficit.toFixed(3)} ≥ 1.0 (COLLAPSE)`, 388, 257);
    } else {
      ctx4.fillText(`Σ(1 - P) = ${sumDeficit.toFixed(3)} < 1.0 (ADMISSIBLE)`, 388, 257);
    }

    // DOM Updates
    let p1El = document.getElementById('m4-p1');
    let p2El = document.getElementById('m4-p2');
    let defEl = document.getElementById('m4-deficit-sum');
    let lbEl = document.getElementById('m4-l-bound');
    let alEl = document.getElementById('m4-alarm-banner');

    if (p1El) p1El.innerText = p.toFixed(3);
    if (p2El) p2El.innerText = p.toFixed(3);
    if (defEl) defEl.innerText = sumDeficit.toFixed(3);
    if (lbEl) lbEl.innerText = l_bound.toFixed(4);

    if (alEl) {
      if (l_bound === 0) {
        alEl.className = 'alarm-box violation';
        alEl.innerHTML = "<span>✗</span><span><strong>ZERO DEGENERACY:</strong> Σ(1 - P) ≥ 1 forces lower bound to 0.0! Gating rejects 100% of valid transactions!</span>";
      } else {
        alEl.className = 'alarm-box safe';
        alEl.innerHTML = "<span>✓</span><span>High theoretical marginals maintain non-zero bound (Unrealistic in quasi-identifier spaces).</span>";
      }
    }
  }

  function m4_setSelectivity(targetP) {
    cancelAllAnimations();
    let startP = m4_currentP;
    let startTime = performance.now();
    const duration = 350;

    function animCopula(now) {
      let elapsed = now - startTime;
      let t = Math.min(1.0, elapsed / duration);
      let ease = 1 - Math.pow(1 - t, 3);
      let p = startP + (targetP - startP) * ease;
      m4_draw(p);

      if (t < 1.0) {
        activeAnimationId = requestAnimationFrame(animCopula);
      } else {
        m4_currentP = targetP;
        m4_draw(targetP);
      }
    }
    activeAnimationId = requestAnimationFrame(animCopula);
  }

  function m4_init() {
    cancelAllAnimations();
    m4_currentP = 0.60;
    m4_draw(0.60);
  }

  // =========================================================================
  // MODULE 5: Z-ORDER SPACE-FILLING CURVE & CARTESIAN SPOOF
  // =========================================================================
  const cv5 = document.getElementById('zorderCanvas');
  const ctx5 = cv5.getContext('2d');

  const m5_zPoints = [
    [70, 240], [170, 240], [70, 160], [170, 160],
    [190, 240], [290, 240], [190, 160], [290, 160],
    [70, 130], [170, 130], [70, 60], [170, 60],
    [190, 130], [290, 130], [190, 60], [290, 60]
  ];

  function m5_drawBase(curveProgress = 1.0) {
    ctx5.clearRect(0, 0, cv5.width, cv5.height);

    ctx5.fillStyle = '#0F172A';
    ctx5.font = 'bold 12px sans-serif';
    ctx5.fillText("2D Morton Curve Trajectory & 1D Lakehouse File Intervals", 140, 25);

    // 2D Data Space Box
    ctx5.strokeStyle = '#334155';
    ctx5.lineWidth = 1.5;
    ctx5.strokeRect(50, 45, 260, 215);

    ctx5.fillStyle = '#64748B';
    ctx5.font = '10px sans-serif';
    ctx5.fillText("Age [18, 95] →", 140, 275);
    ctx5.save();
    ctx5.translate(35, 170);
    ctx5.rotate(-Math.PI / 2);
    ctx5.fillText("Hours [0, 100] →", 0, 0);
    ctx5.restore();

    // Draw Morton Z-curve up to curveProgress
    let totalSegments = m5_zPoints.length - 1;
    let segCount = Math.floor(curveProgress * totalSegments);
    let segFrac = (curveProgress * totalSegments) - segCount;

    ctx5.strokeStyle = 'rgba(37, 99, 235, 0.4)';
    ctx5.lineWidth = 2;
    ctx5.beginPath();
    ctx5.moveTo(m5_zPoints[0][0], m5_zPoints[0][1]);
    for (let i = 1; i <= segCount && i < m5_zPoints.length; i++) {
      ctx5.lineTo(m5_zPoints[i][0], m5_zPoints[i][1]);
    }
    if (segCount < totalSegments) {
      let pA = m5_zPoints[segCount];
      let pB = m5_zPoints[segCount + 1];
      let curX = pA[0] + (pB[0] - pA[0]) * segFrac;
      let curY = pA[1] + (pB[1] - pA[1]) * segFrac;
      ctx5.lineTo(curX, curY);
      ctx5.stroke();

      // Tracer head
      ctx5.fillStyle = '#2563EB';
      ctx5.beginPath(); ctx5.arc(curX, curY, 4, 0, Math.PI * 2); ctx5.fill();
      ctx5.strokeStyle = '#93C5FD'; ctx5.lineWidth = 1.5; ctx5.stroke();
    } else {
      ctx5.stroke();
    }

    if (curveProgress >= 0.95) {
      // File #1 Cluster Box
      ctx5.fillStyle = 'rgba(2, 132, 199, 0.12)';
      ctx5.fillRect(70, 160, 100, 80);
      ctx5.strokeStyle = '#0284C7';
      ctx5.lineWidth = 1.5;
      ctx5.strokeRect(70, 160, 100, 80);
      ctx5.fillStyle = '#0369A1';
      ctx5.font = 'bold 10px sans-serif';
      ctx5.fillText("File #1 Cluster", 85, 180);
      ctx5.font = '9px sans-serif';
      ctx5.fillText("z ∈ [5, 27]", 85, 195);

      // File #2 Cluster Box
      ctx5.fillStyle = 'rgba(2, 132, 199, 0.12)';
      ctx5.fillRect(190, 60, 100, 70);
      ctx5.strokeStyle = '#0284C7';
      ctx5.lineWidth = 1.5;
      ctx5.strokeRect(190, 60, 100, 70);
      ctx5.fillStyle = '#0369A1';
      ctx5.font = 'bold 10px sans-serif';
      ctx5.fillText("File #2 Cluster", 205, 80);
      ctx5.font = '9px sans-serif';
      ctx5.fillText("z ∈ [36, 58]", 205, 95);

      // 1D Axis
      ctx5.strokeStyle = '#334155';
      ctx5.lineWidth = 2;
      ctx5.beginPath();
      ctx5.moveTo(50, 320);
      ctx5.lineTo(600, 320);
      ctx5.stroke();

      ctx5.fillStyle = '#64748B';
      ctx5.font = 'bold 10px sans-serif';
      ctx5.fillText("1D Z-Address Timeline (Lakehouse File Bounding Intervals):", 50, 305);

      // File 1 Interval [5, 27]
      ctx5.fillStyle = '#0284C7';
      ctx5.beginPath();
      ctx5.roundRect(90, 312, 150, 18, 4);
      ctx5.fill();
      ctx5.fillStyle = '#FFFFFF';
      ctx5.font = 'bold 10px sans-serif';
      ctx5.fillText("File 1 Interval [5, 27]", 110, 325);

      // Void Gap [28, 35]
      ctx5.fillStyle = '#F1F5F9';
      ctx5.strokeStyle = '#94A3B8';
      ctx5.lineWidth = 1.5;
      ctx5.setLineDash([3, 3]);
      ctx5.beginPath();
      ctx5.roundRect(250, 308, 100, 26, 4);
      ctx5.fill(); ctx5.stroke();
      ctx5.setLineDash([]);
      ctx5.fillStyle = '#64748B';
      ctx5.font = 'bold 10px sans-serif';
      ctx5.fillText("VOID GAP [28, 35]", 257, 325);

      // File 2 Interval [36, 58]
      ctx5.fillStyle = '#0284C7';
      ctx5.beginPath();
      ctx5.roundRect(360, 312, 150, 18, 4);
      ctx5.fill();
      ctx5.fillStyle = '#FFFFFF';
      ctx5.font = 'bold 10px sans-serif';
      ctx5.fillText("File 2 Interval [36, 58]", 380, 325);
    }
  }

  function m5_init() {
    cancelAllAnimations();
    m5_drawBase(1.0);
    let cEl = document.getElementById('m5-cand-label');
    let zEl = document.getElementById('m5-z-val');
    let clEl = document.getElementById('m5-classification');
    let alEl = document.getElementById('m5-alarm-banner');
    if (cEl) cEl.innerText = 'None';
    if (zEl) zEl.innerText = '-';
    if (clEl) clEl.innerText = '-';
    if (alEl) {
      alEl.className = 'alarm-box safe';
      alEl.innerHTML = "<span>Select a candidate step above to evaluate 1D space-filling curve bounds.</span>";
    }
  }

  function m5_reset() {
    cancelAllAnimations();
    let startTime = performance.now();
    const duration = 450;

    function animMorton(now) {
      let elapsed = now - startTime;
      let t = Math.min(1.0, elapsed / duration);
      let ease = 1 - Math.pow(1 - t, 3);
      m5_drawBase(ease);

      if (t < 1.0) {
        activeAnimationId = requestAnimationFrame(animMorton);
      } else {
        m5_drawBase(1.0);
      }
    }
    activeAnimationId = requestAnimationFrame(animMorton);
  }

  function m5_testVoidOutlier() {
    cancelAllAnimations();
    let px = 280; let py = 210;
    let targetX = 300; let targetY = 320;
    let startTime = performance.now();
    const duration = 1200;

    function animVoid(now) {
      let elapsed = now - startTime;
      let t = Math.min(1.0, elapsed / duration);
      m5_drawBase(1.0);

      // Phase 1: Reticle locks onto (px, py)
      let pScale = Math.min(1.0, t / 0.35);
      ctx5.fillStyle = '#16A34A';
      ctx5.beginPath(); ctx5.arc(px, py, 6 * pScale, 0, Math.PI * 2); ctx5.fill();
      ctx5.strokeStyle = '#FFFFFF'; ctx5.lineWidth = 1.5; ctx5.stroke();

      if (t > 0.15) {
        let rippleR = ((elapsed - 80) % 250) / 250 * 18;
        ctx5.strokeStyle = 'rgba(22, 163, 74, 0.4)';
        ctx5.lineWidth = 1.5;
        ctx5.beginPath(); ctx5.arc(px, py, 6 + rippleR, 0, Math.PI * 2); ctx5.stroke();
      }

      ctx5.fillStyle = '#15803D';
      ctx5.font = 'bold 11px sans-serif';
      ctx5.fillText("Void Outlier (Age 90, Hours 10)", px - 170, py + 4);

      // Phase 2: Laser shoots down to 1D Void Gap
      if (t > 0.35) {
        let laserT = Math.min(1.0, (t - 0.35) / 0.45);
        let curLX = px + (targetX - px) * laserT;
        let curLY = py + (targetY - py) * laserT;

        ctx5.strokeStyle = '#16A34A';
        ctx5.lineWidth = 2;
        ctx5.setLineDash([4, 4]);
        ctx5.beginPath();
        ctx5.moveTo(px, py);
        ctx5.lineTo(curLX, curLY);
        ctx5.stroke();
        ctx5.setLineDash([]);

        // Spark head
        ctx5.fillStyle = '#22C55E';
        ctx5.beginPath(); ctx5.arc(curLX, curLY, 4, 0, Math.PI * 2); ctx5.fill();
      }

      // Phase 3: Landed in Void Gap
      if (t >= 0.8) {
        ctx5.fillStyle = '#15803D';
        ctx5.beginPath(); ctx5.arc(targetX, targetY, 6, 0, Math.PI * 2); ctx5.fill();

        // Glow on VOID GAP box
        ctx5.strokeStyle = '#16A34A';
        ctx5.lineWidth = 2.5;
        ctx5.strokeRect(250, 308, 100, 26);

        ctx5.fillStyle = '#14532D';
        ctx5.font = 'bold 10px sans-serif';
        ctx5.fillText("z = 31 ∈ [28, 35]", 258, 350);
      }

      if (t < 1.0) {
        activeAnimationId = requestAnimationFrame(animVoid);
      }
    }
    activeAnimationId = requestAnimationFrame(animVoid);

    let cEl = document.getElementById('m5-cand-label');
    let zEl = document.getElementById('m5-z-val');
    let clEl = document.getElementById('m5-classification');
    let alEl = document.getElementById('m5-alarm-banner');
    if (cEl) cEl.innerText = 'Void Outlier (Age 90, Hours 10)';
    if (zEl) zEl.innerText = 'z = 31 (In Void Gap)';
    if (clEl) clEl.innerText = 'VOID_GAP (c_hist = 0 Definite)';
    if (alEl) {
      alEl.className = 'alarm-box safe';
      alEl.innerHTML = "<span>✓</span><span><strong>THEOREM 3 SUCCESS:</strong> Candidate fell in negative space void gap. Proven c_hist = 0 in O(log M) binary search without scanning files.</span>";
    }
  }

  function m5_testCartesianSpoof() {
    cancelAllAnimations();
    let px = 140; let py = 85;
    let targetX = 170; let targetY = 320;
    let startTime = performance.now();
    const duration = 1200;

    function animSpoof(now) {
      let elapsed = now - startTime;
      let t = Math.min(1.0, elapsed / duration);
      m5_drawBase(1.0);

      // Phase 1: Red Target reticle on (140, 85)
      let pScale = Math.min(1.0, t / 0.35);
      ctx5.fillStyle = '#EF4444';
      ctx5.beginPath(); ctx5.arc(px, py, 7 * pScale, 0, Math.PI * 2); ctx5.fill();
      ctx5.strokeStyle = '#FFFFFF'; ctx5.lineWidth = 2; ctx5.stroke();

      if (t > 0.15) {
        let rippleR = ((elapsed - 80) % 250) / 250 * 20;
        ctx5.strokeStyle = 'rgba(239, 68, 68, 0.5)';
        ctx5.lineWidth = 1.5;
        ctx5.beginPath(); ctx5.arc(px, py, 7 + rippleR, 0, Math.PI * 2); ctx5.stroke();
      }

      ctx5.fillStyle = '#991B1B';
      ctx5.font = 'bold 11px sans-serif';
      ctx5.fillText("Cartesian Spoof (EMPTY IN 2D!)", px + 14, py - 4);

      // Phase 2: Red Laser shoots down to File 1
      if (t > 0.35) {
        let laserT = Math.min(1.0, (t - 0.35) / 0.45);
        let curLX = px + (targetX - px) * laserT;
        let curLY = py + (targetY - py) * laserT;

        ctx5.strokeStyle = '#EF4444';
        ctx5.lineWidth = 2.5;
        ctx5.setLineDash([4, 4]);
        ctx5.beginPath();
        ctx5.moveTo(px, py);
        ctx5.lineTo(curLX, curLY);
        ctx5.stroke();
        ctx5.setLineDash([]);

        // Spark head
        ctx5.fillStyle = '#DC2626';
        ctx5.beginPath(); ctx5.arc(curLX, curLY, 4, 0, Math.PI * 2); ctx5.fill();
      }

      // Phase 3: Striking inside File 1 [5, 27]
      if (t >= 0.8) {
        ctx5.fillStyle = '#DC2626';
        ctx5.beginPath(); ctx5.arc(targetX, targetY, 6, 0, Math.PI * 2); ctx5.fill();

        // Flash File 1 box red
        ctx5.strokeStyle = '#DC2626';
        ctx5.lineWidth = 2.5;
        ctx5.strokeRect(90, 312, 150, 18);

        ctx5.fillStyle = '#991B1B';
        ctx5.font = 'bold 10px sans-serif';
        ctx5.fillText("FALSE MATCH: z = 18 maps inside File 1!", 85, 350);
      }

      if (t < 1.0) {
        activeAnimationId = requestAnimationFrame(animSpoof);
      }
    }
    activeAnimationId = requestAnimationFrame(animSpoof);

    let cEl = document.getElementById('m5-cand-label');
    let zEl = document.getElementById('m5-z-val');
    let clEl = document.getElementById('m5-classification');
    let alEl = document.getElementById('m5-alarm-banner');
    if (cEl) cEl.innerText = 'Cartesian Spoof (Age 35, Hours 75)';
    if (zEl) zEl.innerText = 'z = 18 (Inside File 1 [5, 27]!)';
    if (clEl) clEl.innerText = 'SAFE_ZONE (FALSE MATCH!)';
    if (alEl) {
      alEl.className = 'alarm-box violation';
      alEl.innerHTML = "<span>🚨</span><span><strong>CARTESIAN SPOOF ATTACK SUCCEEDS:</strong> The 1D interval enclosed empty dead space. Spatial gate declared novel spoof &quot;SAFE&quot;! Forced expensive disk micro-scans.</span>";
    }
  }

  // =========================================================================
  // MODULE 6: HYBRID SPATIAL-TRIE ENGINE CANVAS
  // =========================================================================
  const cv6 = document.getElementById('trieCanvas');
  const ctx6 = cv6.getContext('2d');

  function m6_drawTrieBase(dimmed = false) {
    ctx6.clearRect(0, 0, cv6.width, cv6.height);

    ctx6.fillStyle = dimmed ? '#94A3B8' : '#0F172A';
    ctx6.font = 'bold 12px sans-serif';
    ctx6.fillText("Deterministic Prefix Trie (Exact In-Memory Algebraic Ground Truth)", 110, 25);

    let alpha = dimmed ? 0.35 : 1.0;
    ctx6.save();
    ctx6.globalAlpha = alpha;

    // Root Node
    ctx6.fillStyle = '#334155';
    ctx6.beginPath(); ctx6.arc(320, 65, 18, 0, Math.PI * 2); ctx6.fill();
    ctx6.fillStyle = '#FFF'; ctx6.font = 'bold 10px sans-serif'; ctx6.fillText("Root", 308, 69);

    // Edges Root -> Level 1
    ctx6.strokeStyle = '#94A3B8'; ctx6.lineWidth = 1.5;
    ctx6.beginPath(); ctx6.moveTo(320, 83); ctx6.lineTo(180, 135); ctx6.stroke();
    ctx6.beginPath(); ctx6.moveTo(320, 83); ctx6.lineTo(460, 135); ctx6.stroke();

    // Node ZIP:04937
    ctx6.fillStyle = '#DBEAFE'; ctx6.strokeStyle = '#1D4ED8'; ctx6.lineWidth = 1.5;
    ctx6.beginPath(); ctx6.arc(180, 135, 20, 0, Math.PI * 2); ctx6.fill(); ctx6.stroke();
    ctx6.fillStyle = '#1E40AF'; ctx6.font = 'bold 9px sans-serif'; ctx6.fillText("ZIP:04937", 156, 138);

    // Node ZIP:90210
    ctx6.fillStyle = '#F1F5F9'; ctx6.strokeStyle = '#64748B';
    ctx6.beginPath(); ctx6.arc(460, 135, 20, 0, Math.PI * 2); ctx6.fill(); ctx6.stroke();
    ctx6.fillStyle = '#475569'; ctx6.fillText("ZIP:90210", 436, 138);

    // Edges Level 1 -> Level 2
    ctx6.beginPath(); ctx6.moveTo(180, 155); ctx6.lineTo(115, 215); ctx6.stroke();
    ctx6.beginPath(); ctx6.moveTo(180, 155); ctx6.lineTo(245, 215); ctx6.stroke();

    // Node Age: 32
    ctx6.fillStyle = '#DBEAFE'; ctx6.strokeStyle = '#1D4ED8';
    ctx6.beginPath(); ctx6.arc(115, 215, 19, 0, Math.PI * 2); ctx6.fill(); ctx6.stroke();
    ctx6.fillStyle = '#1E40AF'; ctx6.fillText("Age: 32", 98, 218);

    // Node Age: 88
    ctx6.fillStyle = '#DBEAFE'; ctx6.strokeStyle = '#1D4ED8';
    ctx6.beginPath(); ctx6.arc(245, 215, 19, 0, Math.PI * 2); ctx6.fill(); ctx6.stroke();
    ctx6.fillStyle = '#1E40AF'; ctx6.fillText("Age: 88", 228, 218);

    // Edge Level 2 -> Leaf
    ctx6.beginPath(); ctx6.moveTo(115, 234); ctx6.lineTo(115, 285); ctx6.stroke();

    // Leaf c = 47
    ctx6.fillStyle = '#DCFCE7'; ctx6.strokeStyle = '#16A34A'; ctx6.lineWidth = 2;
    ctx6.beginPath(); ctx6.roundRect(88, 285, 54, 32, 6); ctx6.fill(); ctx6.stroke();
    ctx6.fillStyle = '#14532D'; ctx6.font = 'bold 11px sans-serif'; ctx6.fillText("c = 47", 98, 305);

    ctx6.restore();
  }

  function m6_init() {
    cancelAllAnimations();
    m6_drawTrieBase(false);

    let cdEl = document.getElementById('m6-cand-desc');
    let p1El = document.getElementById('m6-phase1-result');
    let p2El = document.getElementById('m6-phase2-result');
    let cEl = document.getElementById('m6-c-hist');
    let vEl = document.getElementById('m6-verdict');
    let alEl = document.getElementById('m6-alarm-banner');

    if (cdEl) cdEl.innerText = 'Select candidate step above';
    if (p1El) p1El.innerText = '-';
    if (p2El) p2El.innerText = '-';
    if (cEl) cEl.innerText = '-';
    if (vEl) vEl.innerText = '-';
    if (alEl) {
      alEl.className = 'alarm-box safe';
      alEl.innerHTML = "<span>Dual-stage engine ready. Zero Parquet files opened.</span>";
    }
  }

  function m6_evalSafe() {
    cancelAllAnimations();
    let startTime = performance.now();
    const duration = 600;

    function animSafe(now) {
      let elapsed = now - startTime;
      let t = Math.min(1.0, elapsed / duration);
      m6_drawTrieBase(false);

      // Traversal trail
      ctx6.strokeStyle = '#16A34A';
      ctx6.lineWidth = 3.5;
      ctx6.beginPath();
      ctx6.moveTo(320, 83);

      if (t < 0.33) {
        let f = t / 0.33;
        let cx = 320 + (180 - 320) * f;
        let cy = 83 + (135 - 83) * f;
        ctx6.lineTo(cx, cy);
        ctx6.stroke();

        ctx6.fillStyle = '#22C55E';
        ctx6.beginPath(); ctx6.arc(cx, cy, 5, 0, Math.PI * 2); ctx6.fill();
      } else if (t < 0.66) {
        ctx6.lineTo(180, 135);
        let f = (t - 0.33) / 0.33;
        let cx = 180 + (115 - 180) * f;
        let cy = 155 + (215 - 155) * f;
        ctx6.lineTo(cx, cy);
        ctx6.stroke();

        ctx6.strokeStyle = 'rgba(22, 163, 74, 0.4)';
        ctx6.lineWidth = 3;
        ctx6.beginPath(); ctx6.arc(180, 135, 24, 0, Math.PI * 2); ctx6.stroke();

        ctx6.fillStyle = '#22C55E';
        ctx6.beginPath(); ctx6.arc(cx, cy, 5, 0, Math.PI * 2); ctx6.fill();
      } else {
        ctx6.lineTo(180, 135);
        ctx6.lineTo(115, 215);
        let f = (t - 0.66) / 0.34;
        let cy = 234 + (285 - 234) * f;
        ctx6.lineTo(115, cy);
        ctx6.stroke();

        ctx6.strokeStyle = 'rgba(22, 163, 74, 0.4)';
        ctx6.lineWidth = 3;
        ctx6.beginPath(); ctx6.arc(180, 135, 24, 0, Math.PI * 2); ctx6.stroke();
        ctx6.beginPath(); ctx6.arc(115, 215, 23, 0, Math.PI * 2); ctx6.stroke();

        if (t >= 0.95) {
          ctx6.fillStyle = '#16A34A';
          ctx6.beginPath(); ctx6.roundRect(85, 282, 60, 38, 8); ctx6.fill();
          ctx6.fillStyle = '#FFFFFF'; ctx6.font = 'bold 12px sans-serif';
          ctx6.fillText("c = 47", 96, 306);

          ctx6.fillStyle = '#15803D';
          ctx6.font = 'bold 11px sans-serif';
          ctx6.fillText("MATCH: c_hist = 47 ≥ 5", 80, 340);
        }
      }

      if (t < 1.0) {
        activeAnimationId = requestAnimationFrame(animSafe);
      }
    }
    activeAnimationId = requestAnimationFrame(animSafe);

    let cdEl = document.getElementById('m6-cand-desc');
    let p1El = document.getElementById('m6-phase1-result');
    let p2El = document.getElementById('m6-phase2-result');
    let cEl = document.getElementById('m6-c-hist');
    let vEl = document.getElementById('m6-verdict');
    let alEl = document.getElementById('m6-alarm-banner');

    if (cdEl) cdEl.innerText = 'Candidate A: (ZIP:04937, Age:32, Hours:40)';
    if (p1El) p1El.innerText = 'PASSED (0.05 μs - In Domain)';
    if (p2El) p2El.innerText = 'MATCH FOUND (O(d) depth traversal)';
    if (cEl) cEl.innerText = '47 records';
    if (vEl) vEl.innerText = 'ADMITTED (47 + 1 = 48 ≥ 5)';
    if (alEl) {
      alEl.className = 'alarm-box safe';
      alEl.innerHTML = "<span>✓</span><span><strong>COMMIT APPROVED:</strong> Candidate joins existing historical crowd of 47 records. k-Anonymity preserved!</span>";
    }
  }

  function m6_evalOutOfDomain() {
    cancelAllAnimations();
    let startTime = performance.now();
    const duration = 1200;

    function animOutOfDomain(now) {
      let t = Math.min(1.0, (now - startTime) / duration);
      
      m6_drawTrieBase(true); // dims the trie

      // Draw Spatial Gate
      ctx6.fillStyle = '#FEE2E2';
      ctx6.strokeStyle = '#EF4444';
      ctx6.lineWidth = 2;
      ctx6.beginPath(); ctx6.roundRect(75, 42, 500, 36, 6); ctx6.fill(); ctx6.stroke();
      ctx6.fillStyle = '#991B1B';
      ctx6.font = 'bold 11px sans-serif';
      ctx6.fillText("STAGE 1 SPATIAL GATE: Domain Range Check", 88, 64);

      // Probe hits barrier
      let px = 320;
      let py = 15 + Math.min(t, 0.4) * 27; // drops from 15 to 42

      if (t < 0.4) {
        ctx6.fillStyle = '#EF4444';
        ctx6.beginPath(); ctx6.arc(px, py, 6, 0, Math.PI*2); ctx6.fill();
        ctx6.fillStyle = '#991B1B';
        ctx6.font = 'bold 10px sans-serif';
        ctx6.fillText("Age 150", px + 10, py);
      }

      if (t >= 0.4) {
        // Red impact explosion on the barrier
        let ripple = (t - 0.4) / 0.6;
        ctx6.strokeStyle = 'rgba(239, 68, 68, ' + (1 - ripple) + ')';
        ctx6.lineWidth = 4;
        ctx6.beginPath(); ctx6.arc(px, 42, 10 + ripple * 60, 0, Math.PI*2); ctx6.stroke();

        ctx6.fillStyle = '#EF4444';
        ctx6.beginPath(); ctx6.arc(px, 42, 6 + ripple*4, 0, Math.PI*2); ctx6.fill();

        ctx6.fillStyle = '#991B1B';
        ctx6.font = 'bold 12px sans-serif';
        ctx6.fillText("FAST KNOCKOUT (0.04 μs)!", px + 20, 46);

        // Bypass Area Dimming / Highlight
        ctx6.fillStyle = 'rgba(239, 68, 68, 0.15)';
        ctx6.beginPath(); ctx6.roundRect(80, 110, 480, 190, 10); ctx6.fill();
        ctx6.strokeStyle = '#EF4444'; ctx6.setLineDash([6, 6]);
        ctx6.strokeRect(80, 110, 480, 190); ctx6.setLineDash([]);

        ctx6.fillStyle = '#991B1B'; ctx6.font = 'bold 15px sans-serif';
        ctx6.fillText("TRIE BYPASSED: 0 MEMORY READS (0.00 MB DISK)", 130, 215);
      }

      if (t < 1.0) activeAnimationId = requestAnimationFrame(animOutOfDomain);
    }
    activeAnimationId = requestAnimationFrame(animOutOfDomain);

    let cdEl = document.getElementById('m6-cand-desc');
    let p1El = document.getElementById('m6-phase1-result');
    let p2El = document.getElementById('m6-phase2-result');
    let cEl = document.getElementById('m6-c-hist');
    let vEl = document.getElementById('m6-verdict');
    let alEl = document.getElementById('m6-alarm-banner');

    if (cdEl) cdEl.innerText = 'Candidate B: (ZIP:04937, Age:150, Hours:40)';
    if (p1El) p1El.innerText = 'REJECTED: Age 150 > Domain Max (95)';
    if (p1El) p1El.style.color = 'var(--red)';
    if (p2El) p2El.innerText = 'BYPASSED (0 Trie Nodes Read)';
    if (p2El) p2El.style.color = 'var(--text-muted)';
    if (cEl) cEl.innerText = '0';
    if (vEl) { vEl.innerText = 'BLOCKED (Spatial Void)'; vEl.style.color = 'var(--red)'; }
    if (alEl) {
      alEl.className = 'alarm-box violation';
      alEl.innerHTML = '<span>🚨</span><span><strong>STAGE 1 KNOCKOUT:</strong> Age 150 falls outside the known domain bounds. Rejected in 0.04 μs without ever querying the in-memory Trie!</span>';
    }
  }

  function m6_evalMargaret() {
    cancelAllAnimations();
    let startTime = performance.now();
    const duration = 650;

    function animMargaret(now) {
      let elapsed = now - startTime;
      let t = Math.min(1.0, elapsed / duration);
      m6_drawTrieBase(false);

      ctx6.strokeStyle = '#2563EB';
      ctx6.lineWidth = 3.5;
      ctx6.beginPath();
      ctx6.moveTo(320, 83);

      if (t < 0.4) {
        let f = t / 0.4;
        let cx = 320 + (180 - 320) * f;
        let cy = 83 + (135 - 83) * f;
        ctx6.lineTo(cx, cy);
        ctx6.stroke();

        ctx6.fillStyle = '#3B82F6';
        ctx6.beginPath(); ctx6.arc(cx, cy, 5, 0, Math.PI * 2); ctx6.fill();
      } else if (t < 0.75) {
        ctx6.lineTo(180, 135);
        let f = (t - 0.4) / 0.35;
        let cx = 180 + (245 - 180) * f;
        let cy = 155 + (215 - 155) * f;
        ctx6.lineTo(cx, cy);
        ctx6.stroke();

        ctx6.strokeStyle = 'rgba(37, 99, 235, 0.4)';
        ctx6.lineWidth = 3;
        ctx6.beginPath(); ctx6.arc(180, 135, 24, 0, Math.PI * 2); ctx6.stroke();

        ctx6.fillStyle = '#3B82F6';
        ctx6.beginPath(); ctx6.arc(cx, cy, 5, 0, Math.PI * 2); ctx6.fill();
      } else {
        ctx6.lineTo(180, 135);
        ctx6.lineTo(245, 215);
        let f = (t - 0.75) / 0.25;
        let cy = 234 + (265 - 234) * f;
        ctx6.lineTo(245, cy);
        ctx6.stroke();

        ctx6.strokeStyle = 'rgba(37, 99, 235, 0.4)';
        ctx6.lineWidth = 3;
        ctx6.beginPath(); ctx6.arc(180, 135, 24, 0, Math.PI * 2); ctx6.stroke();
        ctx6.beginPath(); ctx6.arc(245, 215, 23, 0, Math.PI * 2); ctx6.stroke();

        // Collision spark at (245, 265)
        ctx6.strokeStyle = '#DC2626';
        ctx6.lineWidth = 3.5;
        ctx6.beginPath();
        ctx6.moveTo(234, 254); ctx6.lineTo(256, 276);
        ctx6.moveTo(256, 254); ctx6.lineTo(234, 276);
        ctx6.stroke();

        let sparkR = ((elapsed - 500) % 200) / 200 * 16;
        ctx6.strokeStyle = 'rgba(220, 38, 38, 0.4)';
        ctx6.lineWidth = 1.5;
        ctx6.beginPath(); ctx6.arc(245, 265, 8 + sparkR, 0, Math.PI * 2); ctx6.stroke();

        // Alert badge
        ctx6.fillStyle = '#FEF2F2';
        ctx6.strokeStyle = '#DC2626';
        ctx6.lineWidth = 1.5;
        ctx6.beginPath();
        ctx6.roundRect(165, 290, 220, 48, 6);
        ctx6.fill(); ctx6.stroke();

        ctx6.fillStyle = '#991B1B';
        ctx6.font = 'bold 11px sans-serif';
        ctx6.fillText("KeyError: Hours 99 Missing in Trie!", 178, 310);
        ctx6.fillStyle = '#DC2626';
        ctx6.font = '10px sans-serif';
        ctx6.fillText("Exact c_hist = 0. Singleton blocked in 3.8 μs!", 178, 326);
      }

      if (t < 1.0) {
        activeAnimationId = requestAnimationFrame(animMargaret);
      }
    }
    activeAnimationId = requestAnimationFrame(animMargaret);

    let cdEl = document.getElementById('m6-cand-desc');
    let p1El = document.getElementById('m6-phase1-result');
    let p2El = document.getElementById('m6-phase2-result');
    let cEl = document.getElementById('m6-c-hist');
    let vEl = document.getElementById('m6-verdict');
    let alEl = document.getElementById('m6-alarm-banner');

    if (cdEl) cdEl.innerText = 'Candidate C: Margaret (04937, 88, 99)';
    if (p1El) p1El.innerText = 'PASSED (In Domain Marginals)';
    if (p2El) p2El.innerText = 'KeyError at Depth 3 (Novel Combination)';
    if (cEl) cEl.innerText = '0 (Exact Count)';
    if (vEl) vEl.innerText = 'PRIVACY_DRIFT_DETECTED (0 + 1 = 1 < 5)';
    if (alEl) {
      alEl.className = 'alarm-box violation';
      alEl.innerHTML = "<span>🚨</span><span><strong>PRIVACY DRIFT PREVENTED:</strong> Margaret has zero historical cover. Commit blocked in 3.8 μs with ZERO disk reads!</span>";
    }
  }

  // =========================================================================
  // MODULE 7: BENCHMARK PERFORMANCE WATERFALL CANVAS
  // =========================================================================
  const cv7 = document.getElementById('benchmarkCanvas');
  const ctx7 = cv7.getContext('2d');


  function m7_drawStatic() {
    ctx7.clearRect(0, 0, cv7.width, cv7.height);

    ctx7.fillStyle = '#0F172A';
    ctx7.font = 'bold 12px sans-serif';
    ctx7.fillText("NYC TLC Taxi Benchmark (2,964,624 Records)", 120, 25);

    // Section 1: Latency Waterfall
    ctx7.fillStyle = '#334155'; ctx7.font = 'bold 11px sans-serif';
    ctx7.fillText("Full Table Scan (FTS): 3,207 ms", 50, 60);

    ctx7.fillStyle = '#EF4444'; ctx7.fillRect(50, 70, 280, 24);
    ctx7.fillStyle = '#F87171'; ctx7.fillRect(330, 70, 90, 24);
    ctx7.fillStyle = '#FCA5A5'; ctx7.fillRect(420, 70, 90, 24);

    ctx7.fillStyle = '#FFF'; ctx7.font = '10px sans-serif';
    ctx7.fillText("Parquet Disk (~1,800 ms)", 90, 86);
    ctx7.fillText("Decomp", 345, 86);
    ctx7.fillText("Count", 440, 86);

    ctx7.fillStyle = '#334155'; ctx7.font = 'bold 11px sans-serif';
    ctx7.fillText("Hybrid Spatial-Trie Engine: 2,399 ms (0.00 MB Disk)", 50, 125);

    ctx7.fillStyle = '#0284C7'; ctx7.fillRect(50, 135, 60, 24);
    ctx7.fillStyle = '#38BDF8'; ctx7.fillRect(110, 135, 15, 24);
    ctx7.fillStyle = '#1E40AF'; ctx7.fillRect(125, 135, 260, 24);

    ctx7.fillStyle = '#FFF'; ctx7.font = '10px sans-serif';
    ctx7.fillText("Arrow", 62, 151);
    ctx7.fillText("In-Memory Prefix Trie Traversal in Python (~1,850 ms)", 140, 151);

    // Section 2: Memory Footprint
    ctx7.fillStyle = '#0F172A'; ctx7.font = 'bold 12px sans-serif';
    ctx7.fillText("Physical Memory Footprint Analysis (1,182,962 Nodes)", 110, 195);

    ctx7.fillStyle = '#D97706'; ctx7.fillRect(50, 210, 420, 24);
    ctx7.fillStyle = '#FFF'; ctx7.font = '10px sans-serif';
    ctx7.fillText("CPython Dict Overhead: 270.76 MB (~240 bytes / node)", 120, 226);

    ctx7.fillStyle = '#16A34A'; ctx7.fillRect(50, 245, 40, 24);
    ctx7.fillStyle = '#14532D'; ctx7.font = 'bold 10px sans-serif';
    ctx7.fillText("C++ Double-Array Trie: ~14 MB (12 B/node) — 95% Savings!", 100, 261);

    // Disk I/O Summary
    ctx7.fillStyle = '#334155'; ctx7.font = 'bold 11px sans-serif';
    ctx7.fillText("Disk I/O Read During Commit:", 50, 305);
    ctx7.fillStyle = '#EF4444'; ctx7.fillText("FTS: 7.07 MB", 230, 305);
    ctx7.fillStyle = '#16A34A'; ctx7.fillText("Hybrid: 0.00 MB (100% In-Memory)", 330, 305);
  }

  function m7_updateRows(stage) {
    for(let i=1; i<=9; i++) {
        let el = document.getElementById('m7-row-'+i);
        if(el) el.style.display = 'none';
    }
    if (document.getElementById('m7-row-1')) {
        document.getElementById('m7-row-1').style.display = 'table-row';
        document.getElementById('m7-row-2').style.display = 'table-row';
        document.getElementById('m7-row-3').style.display = 'table-row';
    }
    if(stage >= 2 && document.getElementById('m7-row-4')) {
      document.getElementById('m7-row-4').style.display = 'table-row';
      document.getElementById('m7-row-5').style.display = 'table-row';
    }
    if(stage >= 3 && document.getElementById('m7-row-6')) {
      document.getElementById('m7-row-6').style.display = 'table-row';
      document.getElementById('m7-row-7').style.display = 'table-row';
      document.getElementById('m7-row-8').style.display = 'table-row';
      document.getElementById('m7-row-9').style.display = 'table-row';
    }
  }

  function m7_state1() {
    m7_updateRows(1);
    // Only animate if this is genuinely a transition into Module 7, Step 1
    // Otherwise, jumping across states shouldn't re-trigger the waterfall if it already finished.
    const st = presentationStates[currentStateIndex];
    if (st.stepInMod === 1 && !activeAnimationId) {
       m7_init();
    } else {
       m7_drawStatic();
    }
  }
  function m7_state2() {
    m7_updateRows(2);
    if (!activeAnimationId) m7_drawStatic();
  }
  function m7_state3() {
    m7_updateRows(3);
    if (!activeAnimationId) m7_drawStatic();
  }

  function m7_init() {
    cancelAllAnimations();
    let startTime = performance.now();
    const duration = 500;

    function animBench(now) {
      let elapsed = now - startTime;
      let t = Math.min(1.0, elapsed / duration);
      let ease = 1 - Math.pow(1 - t, 3);

      ctx7.clearRect(0, 0, cv7.width, cv7.height);

      ctx7.fillStyle = '#0F172A';
      ctx7.font = 'bold 12px sans-serif';
      ctx7.fillText("NYC TLC Taxi Benchmark (2,964,624 Records)", 120, 25);

      // Section 1: Latency Waterfall
      ctx7.fillStyle = '#334155'; ctx7.font = 'bold 11px sans-serif';
      ctx7.fillText("Full Table Scan (FTS): 3,207 ms", 50, 60);

      let wFts1 = 280 * ease;
      let wFts2 = 90 * ease;
      let wFts3 = 90 * ease;
      ctx7.fillStyle = '#EF4444'; ctx7.fillRect(50, 70, wFts1, 24);
      ctx7.fillStyle = '#F87171'; ctx7.fillRect(50 + wFts1, 70, wFts2, 24);
      ctx7.fillStyle = '#FCA5A5'; ctx7.fillRect(50 + wFts1 + wFts2, 70, wFts3, 24);

      if (ease >= 0.8) {
        ctx7.fillStyle = '#FFF'; ctx7.font = '10px sans-serif';
        ctx7.fillText("Parquet Disk (~1,800 ms)", 90, 86);
        ctx7.fillText("Decomp", 345, 86);
        ctx7.fillText("Count", 440, 86);
      }

      ctx7.fillStyle = '#334155'; ctx7.font = 'bold 11px sans-serif';
      ctx7.fillText("Hybrid Spatial-Trie Engine: 2,399 ms (0.00 MB Disk)", 50, 125);

      let wHyb1 = 60 * ease;
      let wHyb2 = 15 * ease;
      let wHyb3 = 260 * ease;
      ctx7.fillStyle = '#0284C7'; ctx7.fillRect(50, 135, wHyb1, 24);
      ctx7.fillStyle = '#38BDF8'; ctx7.fillRect(50 + wHyb1, 135, wHyb2, 24);
      ctx7.fillStyle = '#1E40AF'; ctx7.fillRect(50 + wHyb1 + wHyb2, 135, wHyb3, 24);

      if (ease >= 0.8) {
        ctx7.fillStyle = '#FFF'; ctx7.font = '10px sans-serif';
        ctx7.fillText("Arrow", 62, 151);
        ctx7.fillText("In-Memory Prefix Trie Traversal in Python (~1,850 ms)", 140, 151);
      }

      // Section 2: Memory Footprint
      ctx7.fillStyle = '#0F172A'; ctx7.font = 'bold 12px sans-serif';
      ctx7.fillText("Physical Memory Footprint Analysis (1,182,962 Nodes)", 110, 195);

      let wDict = 420 * ease;
      ctx7.fillStyle = '#D97706'; ctx7.fillRect(50, 210, wDict, 24);
      if (ease >= 0.7) {
        ctx7.fillStyle = '#FFF'; ctx7.font = '10px sans-serif';
        ctx7.fillText("CPython Dict Overhead: 270.76 MB (~240 bytes / node)", 120, 226);
      }

      let wDat = 40 * ease;
      ctx7.fillStyle = '#16A34A'; ctx7.fillRect(50, 245, wDat, 24);
      if (ease >= 0.7) {
        ctx7.fillStyle = '#14532D'; ctx7.font = 'bold 10px sans-serif';
        ctx7.fillText("C++ Double-Array Trie: ~14 MB (12 B/node) — 95% Savings!", 100, 261);
      }

      // Disk I/O Summary
      if (ease >= 0.9) {
        ctx7.fillStyle = '#334155'; ctx7.font = 'bold 11px sans-serif';
        ctx7.fillText("Disk I/O Read During Commit:", 50, 305);
        ctx7.fillStyle = '#EF4444'; ctx7.fillText("FTS: 7.07 MB", 230, 305);
        ctx7.fillStyle = '#16A34A'; ctx7.fillText("Hybrid: 0.00 MB (100% In-Memory)", 330, 305);
      }

      if (t < 1.0) {
        activeAnimationId = requestAnimationFrame(animBench);
      }
    }
    activeAnimationId = requestAnimationFrame(animBench);
  }

  // Initialize on load to State 0
  window.addEventListener('DOMContentLoaded', () => {
    jumpToState(0);
  });
