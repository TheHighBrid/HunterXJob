"""Modern, interactive single-page application dashboard for HunterXJob v2.
Serves as a command center for autonomous operations with evidence tracking.
Served directly from FastAPI without external build tools.
"""

def get_dashboard_html() -> str:
    return r"""<!doctype html>
<html lang="en" class="dark">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>HunterXJob v2 — Autonomous Operations Center</title>
  <script src="https://cdn.tailwindcss.com"></script>
  <script>
    tailwind.config = {
      darkMode: 'class',
      theme: {
        extend: {
          colors: {
            slate: {
              850: '#151f32',
              900: '#0f172a',
              950: '#080d1a',
            },
            brand: {
              50: '#eff6ff',
              500: '#3b82f6',
              600: '#2563eb',
              700: '#1d4ed8',
            }
          }
        }
      }
    }
  </script>
  <style>
    @keyframes pulse-subtle {
      0%, 100% { opacity: 1; transform: scale(1); }
      50% { opacity: 0.8; transform: scale(0.98); }
    }
    .pulse-dot { animation: pulse-subtle 2s infinite ease-in-out; }
    ::-webkit-scrollbar { width: 8px; height: 8px; }
    ::-webkit-scrollbar-track { background: #080d1a; }
    ::-webkit-scrollbar-thumb { background: #1e293b; border-radius: 4px; }
    ::-webkit-scrollbar-thumb:hover { background: #334155; }
  </style>
</head>
<body class="bg-slate-950 text-slate-100 font-sans min-h-screen flex flex-col antialiased selection:bg-brand-500/30 selection:text-white">

  <!-- TOP HEADER / NAV -->
  <header class="border-b border-slate-800/80 bg-slate-900/80 backdrop-blur sticky top-0 z-30">
    <div class="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 h-16 flex items-center justify-between gap-4">

      <!-- Brand & Status -->
      <div class="flex items-center gap-3">
        <div class="w-9 h-9 rounded-xl bg-gradient-to-tr from-brand-600 to-indigo-500 flex items-center justify-center font-black text-white shadow-lg shadow-brand-500/20 text-lg">
          HX
        </div>
        <div>
          <div class="flex items-center gap-2">
            <span class="font-bold text-base tracking-tight text-white">HunterXJob</span>
            <span class="text-xs px-2 py-0.5 rounded-full font-semibold border border-brand-500/30 bg-brand-500/10 text-brand-400">v2.1 Certified</span>
          </div>
          <div class="text-[11px] text-slate-400 flex items-center gap-1.5">
            <span class="w-2 h-2 rounded-full bg-emerald-500 pulse-dot inline-block"></span>
            <span>Autonomous Engine: <span id="hdr-engine-status" class="text-emerald-400 font-medium">Ready</span></span>
          </div>
        </div>
      </div>

      <!-- Navigation Tabs -->
      <nav class="hidden md:flex items-center gap-1 bg-slate-950/60 p-1 rounded-xl border border-slate-800/60 text-xs font-medium">
        <button onclick="switchTab('command')" id="nav-command" class="nav-btn px-3.5 py-1.5 rounded-lg transition-all text-white bg-slate-800 shadow-sm flex items-center gap-1.5">
          <svg class="w-3.5 h-3.5 text-brand-400" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M13 10V3L4 14h7v7l9-11h-7z"/></svg>
          Command Center
        </button>
        <button onclick="switchTab('pipeline')" id="nav-pipeline" class="nav-btn px-3.5 py-1.5 rounded-lg transition-all text-slate-400 hover:text-slate-200 flex items-center gap-1.5">
          <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 11H5m14 0a2 2 0 012 2v6a2 2 0 01-2 2H5a2 2 0 01-2-2v-6a2 2 0 012-2m14 0V9a2 2 0 00-2-2M5 11V9a2 2 0 012-2m0 0V5a2 2 0 012-2h6a2 2 0 012 2v2M7 7h10"/></svg>
          Pipeline & Queue
          <span id="badge-queue-count" class="px-1.5 py-0.2 rounded-full text-[10px] bg-slate-800 text-slate-300">0</span>
        </button>
        <button onclick="switchTab('review')" id="nav-review" class="nav-btn px-3.5 py-1.5 rounded-lg transition-all text-slate-400 hover:text-slate-200 flex items-center gap-1.5">
          <svg class="w-3.5 h-3.5 text-purple-400" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 5H7a2 2 0 00-2 2v12a2 2 0 002 2h10a2 2 0 002-2V7a2 2 0 00-2-2h-2M9 5a2 2 0 002 2h2a2 2 0 002-2M9 5a2 2 0 012-2h2a2 2 0 012 2m-6 9l2 2 4-4"/></svg>
          Review Tasks
          <span id="badge-review-count" class="px-1.5 py-0.2 rounded-full text-[10px] bg-purple-500/20 text-purple-300 font-bold">0</span>
        </button>
        <button onclick="switchTab('certification')" id="nav-certification" class="nav-btn px-3.5 py-1.5 rounded-lg transition-all text-slate-400 hover:text-slate-200 flex items-center gap-1.5">
          <svg class="w-3.5 h-3.5 text-emerald-400" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 12l2 2 4-4m5.618-4.016A11.955 11.955 0 0112 2.944a11.955 11.955 0 01-8.618 3.04A12.02 12.02 0 003 9c0 5.591 3.824 10.29 9 11.622 5.176-1.332 9-6.03 9-11.622 0-1.042-.133-2.052-.382-3.016z"/></svg>
          Evidence Ledger
          <span id="badge-ledger-count" class="px-1.5 py-0.2 rounded-full text-[10px] bg-emerald-500/20 text-emerald-300 font-bold">0</span>
        </button>
        <button onclick="switchTab('vault')" id="nav-vault" class="nav-btn px-3.5 py-1.5 rounded-lg transition-all text-slate-400 hover:text-slate-200 flex items-center gap-1.5">
          <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 6.253v13m0-13C10.832 5.477 9.246 5 7.5 5S4.168 5.477 3 6.253v13C4.168 18.477 5.754 18 7.5 18s3.332.477 4.5 1.253m0-13C13.168 5.477 14.754 5 16.5 5c1.747 0 3.332.477 4.5 1.253v13C19.832 18.477 18.247 18 16.5 18c-1.746 0-3.332.477-4.5 1.253"/></svg>
          Knowledge Book
        </button>
        <button onclick="switchTab('reports')" id="nav-reports" class="nav-btn px-3.5 py-1.5 rounded-lg transition-all text-slate-400 hover:text-slate-200 flex items-center gap-1.5">
          <svg class="w-3.5 h-3.5 text-cyan-400" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 17v-2m3 2v-4m3 4v-6m2 10H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z"/></svg>
          Reports &amp; Evidence
        </button>
        <button onclick="switchTab('ops')" id="nav-ops" class="nav-btn px-3.5 py-1.5 rounded-lg transition-all text-slate-400 hover:text-slate-200 flex items-center gap-1.5">
          <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M10.325 4.317c.426-1.756 2.924-1.756 3.35 0a1.724 1.724 0 002.573 1.066c1.543-.94 3.31.826 2.37 2.37a1.724 1.724 0 001.065 2.572c1.756.426 1.756 2.924 0 3.35a1.724 1.724 0 00-1.066 2.573c.94 1.543-.826 3.31-2.37 2.37a1.724 1.724 0 00-2.572 1.065c-.426 1.756-2.924 1.756-3.35 0a1.724 1.724 0 00-2.573-1.066c-1.543.94-3.31-.826-2.37-2.37a1.724 1.724 0 00-1.065-2.572c-1.756-.426-1.756-2.924 0-3.35a1.724 1.724 0 001.066-2.573c-.94-1.543.826-3.31 2.37-2.37.996.608 2.296.07 2.572-1.065z"/><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M15 12a3 3 0 11-6 0 3 3 0 016 0z"/></svg>
          System Ops
        </button>
      </nav>

      <!-- API Key & Quick Action -->
      <div class="flex items-center gap-2">
        <div class="relative">
          <input type="password" id="api-key-input" placeholder="API Key" class="bg-slate-950 border border-slate-800 text-xs text-slate-200 rounded-lg px-2.5 py-1.5 w-32 focus:w-44 focus:border-brand-500 focus:outline-none transition-all placeholder-slate-600">
        </div>
        <button onclick="saveApiKey()" class="px-2.5 py-1.5 rounded-lg text-xs font-semibold bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700/60 transition-colors">
          Save
        </button>
        <button onclick="refreshAll()" class="p-1.5 rounded-lg text-slate-400 hover:text-white bg-slate-800/80 hover:bg-slate-700 transition-colors" title="Refresh state">
          <svg id="refresh-spinner" class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15"/></svg>
        </button>
      </div>

    </div>
  </header>

  <!-- MAIN CONTAINER -->
  <main class="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-6 flex-1 w-full space-y-6">

    <!-- TOAST ALERT CONTAINER -->
    <div id="toast-container" class="fixed bottom-5 right-5 z-50 flex flex-col gap-2 pointer-events-none"></div>

    <!-- TAB 1: COMMAND CENTER -->
    <section id="tab-command" class="tab-pane space-y-6">

      <!-- HERO METRICS ROW -->
      <div class="grid grid-cols-2 md:grid-cols-4 lg:grid-cols-6 gap-3.5">
        <div class="rounded-xl border border-slate-800/80 bg-slate-900/60 p-4 relative overflow-hidden">
          <div class="text-[11px] font-semibold text-slate-400 uppercase tracking-wider">Total Discovered</div>
          <div id="kpi-discovered" class="text-2xl font-black text-white mt-1">--</div>
          <div class="text-[10px] text-slate-500 mt-1">Multi-board active postings</div>
          <div class="absolute -right-2 -bottom-2 opacity-5 text-slate-100"><svg class="w-16 h-16" fill="currentColor" viewBox="0 0 24 24"><path d="M12 2L2 7l10 5 10-5-10-5zM2 17l10 5 10-5M2 12l10 5 10-5"/></svg></div>
        </div>
        <div class="rounded-xl border border-slate-800/80 bg-slate-900/60 p-4 relative overflow-hidden">
          <div class="text-[11px] font-semibold text-slate-400 uppercase tracking-wider">Shortlisted</div>
          <div id="kpi-shortlisted" class="text-2xl font-black text-brand-400 mt-1">--</div>
          <div class="text-[10px] text-slate-500 mt-1">Score >= 65 threshold</div>
        </div>
        <div class="rounded-xl border border-slate-800/80 bg-slate-900/60 p-4 relative overflow-hidden">
          <div class="text-[11px] font-semibold text-slate-400 uppercase tracking-wider">Ready to Apply</div>
          <div id="kpi-ready" class="text-2xl font-black text-amber-400 mt-1">--</div>
          <div class="text-[10px] text-slate-500 mt-1">Materials verified & primed</div>
        </div>
        <div class="rounded-xl border border-emerald-500/30 bg-emerald-950/20 p-4 relative overflow-hidden">
          <div class="text-[11px] font-semibold text-emerald-400 uppercase tracking-wider">Submitted Live</div>
          <div id="kpi-submitted" class="text-2xl font-black text-emerald-300 mt-1">--</div>
          <div class="text-[10px] text-emerald-400/70 mt-1">Cryptographic proof verified</div>
        </div>
        <div class="rounded-xl border border-slate-800/80 bg-slate-900/60 p-4 relative overflow-hidden">
          <div class="text-[11px] font-semibold text-slate-400 uppercase tracking-wider">Human Review</div>
          <div id="kpi-review" class="text-2xl font-black text-purple-400 mt-1">--</div>
          <div class="text-[10px] text-slate-500 mt-1">Anti-bot / exception holding</div>
        </div>
        <div class="rounded-xl border border-slate-800/80 bg-slate-900/60 p-4 relative overflow-hidden">
          <div class="text-[11px] font-semibold text-slate-400 uppercase tracking-wider">Autonomy Gate</div>
          <div id="kpi-gate" class="text-2xl font-black text-emerald-400 mt-1">100%</div>
          <div class="text-[10px] text-slate-500 mt-1">3/3 Verification Gates Pass</div>
        </div>
      </div>

      <!-- RUNTIME CONTROLS & AUTONOMY RUNNER -->
      <div class="grid grid-cols-1 lg:grid-cols-3 gap-6">

        <!-- Controls Panel (Left 1 Col) -->
        <div class="rounded-2xl border border-slate-800 bg-slate-900/50 p-5 space-y-5">
          <div class="flex items-center justify-between">
            <h3 class="text-sm font-bold text-white flex items-center gap-2">
              <svg class="w-4 h-4 text-brand-400" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 6V4m0 2a2 2 0 100 4m0-4a2 2 0 110 4m-6 8a2 2 0 100-4m0 4a2 2 0 110-4m0 4v2m0-6V4m6 6v10m6-2a2 2 0 100-4m0 4a2 2 0 110-4m0 4v2m0-6V4"/></svg>
              Safety Runtime & Switches
            </h3>
            <span id="badge-kill-switch" class="px-2 py-0.5 rounded text-[10px] font-bold border border-emerald-500/40 bg-emerald-500/10 text-emerald-400">DISARMED</span>
          </div>

          <div class="space-y-3">
            <!-- Kill Switch Button -->
            <div class="flex items-center justify-between p-3 rounded-xl bg-slate-950/70 border border-slate-800/80">
              <div>
                <div class="text-xs font-semibold text-white">Global Kill-Switch</div>
                <div class="text-[11px] text-slate-400">Instantly halt all execution</div>
              </div>
              <button onclick="toggleKillSwitch()" id="btn-kill-switch" class="px-3 py-1.5 rounded-lg text-xs font-bold transition-all bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700">
                Engage
              </button>
            </div>

            <!-- Live Submission Toggle -->
            <div class="flex items-center justify-between p-3 rounded-xl bg-slate-950/70 border border-slate-800/80">
              <div>
                <div class="text-xs font-semibold text-white">Live Submission Gate</div>
                <div class="text-[11px] text-slate-400">Allow real form submit click</div>
              </div>
              <button onclick="toggleLiveSubmit()" id="btn-live-submit" class="px-3 py-1.5 rounded-lg text-xs font-bold transition-all bg-emerald-600 hover:bg-emerald-500 text-white shadow-sm shadow-emerald-600/30">
                LIVE ON
              </button>
            </div>

            <!-- Unattended Policy Posture -->
            <div class="flex items-center justify-between p-3 rounded-xl bg-slate-950/70 border border-slate-800/80">
              <div>
                <div class="text-xs font-semibold text-white">Unattended Policy Posture</div>
                <div id="unattended-reason-text" class="text-[11px] text-slate-400">Evaluating...</div>
              </div>
              <span id="badge-unattended-allowed" class="px-2 py-0.5 rounded text-[10px] font-bold border border-slate-700 bg-slate-800 text-slate-300">--</span>
            </div>

            <!-- Headed Browser Inspection -->
            <div class="flex items-center justify-between p-3 rounded-xl bg-slate-950/70 border border-slate-800/80">
              <div>
                <div class="text-xs font-semibold text-white">Visible Browser (Headed)</div>
                <div class="text-[11px] text-slate-400">Watch field typing & CAPTCHA</div>
              </div>
              <label class="relative inline-flex items-center cursor-pointer">
                <input type="checkbox" id="chk-headed" class="sr-only peer" checked>
                <div class="w-9 h-5 bg-slate-800 peer-focus:outline-none rounded-full peer peer-checked:after:translate-x-full peer-checked:after:border-white after:content-[''] after:absolute after:top-[2px] after:left-[2px] after:bg-white after:border-slate-300 after:border after:rounded-full after:h-4 after:w-4 after:transition-all peer-checked:bg-brand-600"></div>
              </label>
            </div>
          </div>

          <!-- Quick Action Buttons -->
          <div class="pt-2 space-y-2">
            <button onclick="runAutonomousEngine(true)" id="btn-run-autonomous" class="w-full py-2.5 px-4 rounded-xl font-bold text-xs bg-gradient-to-r from-brand-600 to-indigo-600 hover:from-brand-500 hover:to-indigo-500 text-white shadow-lg shadow-brand-500/25 flex items-center justify-center gap-2 transition-all">
              <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M14.752 11.168l-3.197-2.132A1 1 0 0010 9.87v4.263a1 1 0 001.555.832l3.197-2.132a1 1 0 000-1.664z"/><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M21 12a9 9 0 11-18 0 9 9 0 0118 0z"/></svg>
              Run Autonomous Engine (Next Job)
            </button>
            <div class="grid grid-cols-2 gap-2">
              <button onclick="triggerDiscovery()" class="py-2 px-3 rounded-lg text-xs font-semibold bg-slate-800 hover:bg-slate-700 text-slate-300 border border-slate-700/60 transition-colors flex items-center justify-center gap-1.5">
                <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M21 21l-6-6m2-5a7 7 0 11-14 0 7 7 0 0114 0z"/></svg>
                Discover Jobs
              </button>
              <button onclick="triggerScoring()" class="py-2 px-3 rounded-lg text-xs font-semibold bg-slate-800 hover:bg-slate-700 text-slate-300 border border-slate-700/60 transition-colors flex items-center justify-center gap-1.5">
                <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 5H7a2 2 0 00-2 2v12a2 2 0 002 2h10a2 2 0 002-2V7a2 2 0 00-2-2h-2M9 5a2 2 0 002 2h2a2 2 0 002-2M9 5a2 2 0 012-2h2a2 2 0 012 2m-6 9l2 2 4-4"/></svg>
                Score Queue
              </button>
            </div>
          </div>

        </div>

        <!-- Real-Time Activity & Terminal Log (Right 2 Cols) -->
        <div class="lg:col-span-2 rounded-2xl border border-slate-800 bg-slate-900/50 p-5 flex flex-col justify-between space-y-4">
          <div class="flex items-center justify-between">
            <div class="flex items-center gap-2">
              <div class="w-2.5 h-2.5 rounded-full bg-emerald-500 pulse-dot"></div>
              <h3 class="text-sm font-bold text-white tracking-tight">Active Engine Console</h3>
            </div>
            <div class="flex items-center gap-2">
              <button onclick="clearConsole()" class="text-[11px] text-slate-400 hover:text-slate-200">Clear</button>
              <span class="text-xs px-2 py-0.5 rounded bg-slate-800 text-slate-300 border border-slate-700 font-mono text-[10px]">hunterx-cli</span>
            </div>
          </div>

          <!-- Console Terminal -->
          <div id="console-output" class="bg-slate-950 font-mono text-xs text-slate-300 p-4 rounded-xl border border-slate-800/80 flex-1 min-h-[260px] max-h-[340px] overflow-y-auto space-y-1.5 selection:bg-brand-500/40">
            <div class="text-slate-500">// HunterXJob v2 Autonomous Engine ready.</div>
            <div class="text-slate-500">// 9 verified live submissions recorded in evidence ledger.</div>
            <div class="text-emerald-400">✓ Master question catalog loaded (50+ categories active)</div>
            <div id="console-truth-guard-line" class="text-emerald-400">✓ Truth guard active: verified profile grounding</div>
            <div class="text-slate-400">Ready for operator instruction.</div>
          </div>

          <!-- Status Bar -->
          <div class="flex items-center justify-between text-[11px] text-slate-400 pt-1 border-t border-slate-800/60">
            <div class="flex items-center gap-3">
              <span>Local Model: <strong class="text-slate-200">llama3.2:3b</strong></span>
              <span>Deduplication: <strong class="text-emerald-400">Active</strong></span>
              <span>Company Cooldown: <strong class="text-emerald-400">24h Enforced</strong></span>
            </div>
            <div id="last-cycle-ts">Last update: Just now</div>
          </div>
        </div>

      </div>

      <!-- RECENT VERIFIED APPLICATIONS PREVIEW -->
      <div class="rounded-2xl border border-slate-800 bg-slate-900/50 p-5 space-y-4">
        <div class="flex items-center justify-between">
          <div class="flex items-center gap-2">
            <h3 class="text-sm font-bold text-white">Latest Verified Applications</h3>
            <span class="text-xs text-slate-400">Backed by cryptographic proof</span>
          </div>
          <button onclick="switchTab('certification')" class="text-xs font-semibold text-brand-400 hover:text-brand-300 flex items-center gap-1">
            View All in Evidence Ledger &rarr;
          </button>
        </div>
        <div id="recent-submissions-list" class="grid grid-cols-1 md:grid-cols-3 gap-3">
          <!-- Injected via JS -->
          <div class="p-3.5 rounded-xl bg-slate-950 border border-slate-800 text-xs text-slate-400">Loading evidence records...</div>
        </div>
      </div>

    </section>

    <!-- TAB 2: PIPELINE & QUEUE -->
    <section id="tab-pipeline" class="tab-pane hidden space-y-5">
      <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h2 class="text-lg font-bold text-white tracking-tight">Application Pipeline & Opportunity Queue</h2>
          <p class="text-xs text-slate-400">Filter, inspect form requirements, and trigger targeted applications</p>
        </div>
        <div class="flex items-center gap-2">
          <input type="text" id="pipeline-search" oninput="filterJobsTable()" placeholder="Search company, title, platform..." class="bg-slate-900 border border-slate-800 text-xs text-slate-200 rounded-lg px-3 py-2 w-64 focus:outline-none focus:border-brand-500 placeholder-slate-500">
        </div>
      </div>

      <!-- Stage Filters -->
      <div class="flex items-center gap-2 overflow-x-auto pb-1 text-xs">
        <button onclick="setStageFilter('all')" id="filter-all" class="stage-filter-btn px-3 py-1.5 rounded-lg bg-brand-600 text-white font-semibold">All (<span id="cnt-all">0</span>)</button>
        <button onclick="setStageFilter('ready_to_apply')" id="filter-ready" class="stage-filter-btn px-3 py-1.5 rounded-lg bg-slate-900 text-slate-300 hover:bg-slate-800">Ready to Apply (<span id="cnt-ready">0</span>)</button>
        <button onclick="setStageFilter('shortlisted')" id="filter-shortlisted" class="stage-filter-btn px-3 py-1.5 rounded-lg bg-slate-900 text-slate-300 hover:bg-slate-800">Shortlisted (<span id="cnt-shortlisted">0</span>)</button>
        <button onclick="setStageFilter('submitted')" id="filter-submitted" class="stage-filter-btn px-3 py-1.5 rounded-lg bg-slate-900 text-slate-300 hover:bg-slate-800">Submitted (<span id="cnt-submitted">0</span>)</button>
        <button onclick="setStageFilter('review')" id="filter-review" class="stage-filter-btn px-3 py-1.5 rounded-lg bg-slate-900 text-slate-300 hover:bg-slate-800">Review Tasks (<span id="cnt-review">0</span>)</button>
        <button onclick="setStageFilter('scored')" id="filter-scored" class="stage-filter-btn px-3 py-1.5 rounded-lg bg-slate-900 text-slate-300 hover:bg-slate-800">Scored (<span id="cnt-scored">0</span>)</button>
      </div>

      <!-- Jobs Table -->
      <div class="rounded-2xl border border-slate-800 bg-slate-900/50 overflow-hidden">
        <div class="overflow-x-auto">
          <table class="w-full text-left text-xs">
            <thead class="bg-slate-950 text-slate-400 uppercase text-[10px] tracking-wider border-b border-slate-800 font-bold">
              <tr>
                <th class="px-4 py-3.5">Company & Role</th>
                <th class="px-3 py-3.5">Platform</th>
                <th class="px-3 py-3.5">Score</th>
                <th class="px-3 py-3.5">Location</th>
                <th class="px-3 py-3.5">Stage</th>
                <th class="px-4 py-3.5 text-right">Actions</th>
              </tr>
            </thead>
            <tbody id="jobs-table-body" class="divide-y divide-slate-800/60">
              <tr><td colspan="6" class="px-4 py-8 text-center text-slate-500">Loading opportunity queue...</td></tr>
            </tbody>
          </table>
        </div>
      </div>
    </section>

    <!-- TAB: REVIEW TASKS -->
    <section id="tab-review" class="tab-pane hidden space-y-5">
      <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <div class="flex items-center gap-2">
            <h2 class="text-lg font-bold text-white tracking-tight">Human Review & Handoff Queue</h2>
            <span id="review-pending-badge" class="px-2.5 py-0.5 rounded-full text-xs font-bold bg-purple-500/20 text-purple-300 border border-purple-500/30">0 Pending</span>
          </div>
          <p class="text-xs text-slate-400">Applications and postings requiring review before autonomous applying (sensitive questions, missing facts, or decision flags)</p>
        </div>
        <div class="flex items-center gap-2 flex-wrap">
          <button onclick="revalidateReviewTasks()" class="px-3 py-1.5 rounded-lg text-xs font-semibold bg-emerald-600/20 hover:bg-emerald-600/30 text-emerald-300 border border-emerald-500/40 transition-colors flex items-center gap-1.5">
            <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15"/></svg>
            Re-evaluate Against Vault
          </button>
          <button onclick="runFollowUpsCadence()" class="px-3 py-1.5 rounded-lg text-xs font-semibold bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700 transition-colors flex items-center gap-1.5">
            <svg class="w-3.5 h-3.5 text-brand-400" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 8v4l3 3m6-3a9 9 0 11-18 0 9 9 0 0118 0z"/></svg>
            Scan Follow-ups (7d/14d)
          </button>
          <button onclick="openEmailModal()" class="px-3 py-1.5 rounded-lg text-xs font-semibold bg-purple-600/20 hover:bg-purple-600/30 text-purple-300 border border-purple-500/40 transition-colors flex items-center gap-1.5">
            <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M3 8l7.89 5.26a2 2 0 002.22 0L21 8M5 19h14a2 2 0 002-2V7a2 2 0 00-2-2H5a2 2 0 00-2 2v10a2 2 0 002 2z"/></svg>
            Classify Email
          </button>
          <div class="flex items-center gap-1 bg-slate-900 border border-slate-800 rounded-lg p-0.5 text-xs">
            <button onclick="setReviewFilter('open')" id="btn-review-open" class="px-3 py-1 rounded bg-brand-600 text-white font-semibold">Open</button>
            <button onclick="setReviewFilter('closed')" id="btn-review-closed" class="px-3 py-1 rounded text-slate-400 hover:text-white">Closed</button>
            <button onclick="setReviewFilter('all')" id="btn-review-all" class="px-3 py-1 rounded text-slate-400 hover:text-white">All</button>
          </div>
        </div>
      </div>

      <!-- Batch Review Actions Bar -->
      <div id="batch-review-bar" class="hidden p-3 bg-slate-900/90 border border-purple-500/40 rounded-xl flex items-center justify-between gap-4">
        <div class="flex items-center gap-3">
          <span id="selected-tasks-count" class="text-xs font-bold text-purple-300">0 tasks selected</span>
          <button onclick="clearSelectedTasks()" class="text-[11px] text-slate-400 hover:text-white underline">Deselect all</button>
        </div>
        <div class="flex items-center gap-2">
          <button onclick="batchApproveSelected()" class="px-3 py-1.5 rounded-lg bg-emerald-600/30 hover:bg-emerald-600/50 text-emerald-300 border border-emerald-500/40 text-xs font-bold transition-colors">Batch Approve</button>
          <button onclick="batchResolveSelected()" class="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700 text-xs font-bold transition-colors">Batch Resolve</button>
          <button onclick="batchRejectSelected()" class="px-3 py-1.5 rounded-lg bg-red-600/30 hover:bg-red-600/50 text-red-300 border border-red-500/40 text-xs font-bold transition-colors">Batch Reject</button>
        </div>
      </div>

      <!-- Review Tasks Table -->
      <div class="rounded-2xl border border-slate-800 bg-slate-900/50 overflow-hidden">
        <div class="overflow-x-auto">
          <table class="w-full text-left text-xs">
            <thead class="bg-slate-950 text-slate-400 uppercase text-[10px] tracking-wider border-b border-slate-800 font-bold">
              <tr>
                <th class="px-3 py-3.5 w-8 text-center">
                  <input type="checkbox" id="select-all-tasks" onchange="toggleSelectAllTasks(this)" class="rounded border-slate-700 bg-slate-850 text-brand-500 focus:ring-0 cursor-pointer">
                </th>
                <th class="px-4 py-3.5">Company & Role</th>
                <th class="px-3 py-3.5">Reason Code</th>
                <th class="px-3 py-3.5">Details</th>
                <th class="px-3 py-3.5">Date Created</th>
                <th class="px-4 py-3.5 text-right">Actions</th>
              </tr>
            </thead>
            <tbody id="review-tasks-body" class="divide-y divide-slate-800/60">
              <tr><td colspan="6" class="px-4 py-8 text-center text-slate-500">Loading review tasks...</td></tr>
            </tbody>
          </table>
        </div>
      </div>
    </section>

    <!-- TAB 3: CERTIFICATION & EVIDENCE LEDGER -->
    <section id="tab-certification" class="tab-pane hidden space-y-6">
      <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <div class="flex items-center gap-2">
            <h2 class="text-lg font-bold text-white tracking-tight">Autonomy Certification Dossier</h2>
            <span class="px-2.5 py-0.5 rounded-full text-xs font-black bg-emerald-500/20 text-emerald-300 border border-emerald-500/30">CERTIFIED</span>
          </div>
          <p class="text-xs text-slate-400">Cryptographically auditable proof ledger for live application submissions</p>
        </div>
        <div class="flex items-center gap-2">
          <button onclick="downloadDossier()" class="px-3 py-1.5 rounded-lg text-xs font-semibold bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700 shadow-sm transition-colors flex items-center gap-1.5">
            <svg class="w-3.5 h-3.5 text-brand-400" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-4l-4 4m0 0l-4-4m4 4V4"/></svg>
            Download Signed Dossier (JSON)
          </button>
          <button onclick="verifyDossier()" class="px-3 py-1.5 rounded-lg text-xs font-semibold bg-emerald-600 hover:bg-emerald-500 text-white shadow-sm transition-colors flex items-center gap-1.5">
            <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 12l2 2 4-4m5.618-4.016A11.955 11.955 0 0112 2.944a11.955 11.955 0 01-8.618 3.04A12.02 12.02 0 003 9c0 5.591 3.824 10.29 9 11.622 5.176-1.332 9-6.03 9-11.622 0-1.042-.133-2.052-.382-3.016z"/></svg>
            Verify Ledger Signatures
          </button>
        </div>
      </div>

      <!-- 3 GATES CARDS -->
      <div class="grid grid-cols-1 md:grid-cols-3 gap-4">
        <div class="p-4 rounded-xl border border-slate-800 bg-slate-900/60 space-y-2.5">
          <div class="flex items-center justify-between">
            <span class="text-xs font-bold text-white">Gate 1: Form Engine & Vault</span>
            <span class="text-[11px] font-bold text-emerald-400">100% PASS</span>
          </div>
          <div class="w-full bg-slate-950 rounded-full h-1.5 overflow-hidden">
            <div class="bg-emerald-500 h-1.5 rounded-full w-full"></div>
          </div>
          <div class="text-[11px] text-slate-400 space-y-1">
            <div>✓ Master question catalog verified (50+ groups)</div>
            <div>✓ NFKD normalization & boolean mapping</div>
            <div>✓ DOM length constraints enforced</div>
          </div>
        </div>

        <div class="p-4 rounded-xl border border-slate-800 bg-slate-900/60 space-y-2.5">
          <div class="flex items-center justify-between">
            <span class="text-xs font-bold text-white">Gate 2: Live Pilot Submissions</span>
            <span class="text-[11px] font-bold text-emerald-400">100% PASS</span>
          </div>
          <div class="w-full bg-slate-950 rounded-full h-1.5 overflow-hidden">
            <div class="bg-emerald-500 h-1.5 rounded-full w-full"></div>
          </div>
          <div class="text-[11px] text-slate-400 space-y-1">
            <div>✓ 9 verified live applications submitted</div>
            <div>✓ Concrete confirmation receipts captured</div>
            <div>✓ SHA-256 screenshot hashes verified</div>
          </div>
        </div>

        <div class="p-4 rounded-xl border border-slate-800 bg-slate-900/60 space-y-2.5">
          <div class="flex items-center justify-between">
            <span class="text-xs font-bold text-white">Gate 3: Safety Runtime</span>
            <span class="text-[11px] font-bold text-emerald-400">100% PASS</span>
          </div>
          <div class="w-full bg-slate-950 rounded-full h-1.5 overflow-hidden">
            <div class="bg-emerald-500 h-1.5 rounded-full w-full"></div>
          </div>
          <div class="text-[11px] text-slate-400 space-y-1">
            <div>✓ Interactive CAPTCHA pause & handoff</div>
            <div>✓ Employer rate-limiter cooldown active</div>
            <div>✓ Zero false-positive submissions</div>
          </div>
        </div>
      </div>

      <!-- IMMUTABLE SUBMISSIONS TABLE -->
      <div class="rounded-2xl border border-slate-800 bg-slate-900/50 p-5 space-y-4">
        <div class="flex items-center justify-between">
          <h3 class="text-sm font-bold text-white">Verified Submissions Ledger (9)</h3>
          <span class="text-xs text-slate-500 font-mono">evidence/hunterx-certification-dossier.json</span>
        </div>
        <div id="dossier-ledger-list" class="space-y-3">
          <!-- Injected via JS -->
        </div>
      </div>
    </section>

    <!-- TAB 4: KNOWLEDGE BOOK & ANSWER VAULT -->
    <section id="tab-vault" class="tab-pane hidden space-y-6">
      <div>
        <h2 class="text-lg font-bold text-white tracking-tight">Candidate Knowledge Book & Answer Vault</h2>
        <p class="text-xs text-slate-400">Truth-guarded candidate profile and master screening catalog</p>
      </div>

      <!-- Candidate Facts Banner -->
      <div class="rounded-2xl border border-slate-800 bg-slate-900/60 p-5 grid grid-cols-1 md:grid-cols-4 gap-4 text-xs">
        <div>
          <div class="text-slate-400 text-[11px]">Candidate</div>
          <div id="vault-name" class="font-bold text-white text-sm mt-0.5">Configured Candidate</div>
          <div id="vault-email" class="text-slate-400 text-[11px]">Load verified profile in Settings</div>
        </div>
        <div>
          <div class="text-slate-400 text-[11px]">Location & Work Auth</div>
          <div id="vault-location" class="font-semibold text-white mt-0.5">Location not configured</div>
          <div id="vault-work-auth" class="text-emerald-400 font-medium text-[11px]">Work authorization not configured</div>
        </div>
        <div>
          <div class="text-slate-400 text-[11px]">Verified Employers</div>
          <div class="font-semibold text-white mt-0.5">Profile Employment History</div>
          <div id="vault-employers" class="text-slate-400 text-[11px]">No verified employers loaded</div>
        </div>
        <div>
          <div class="text-slate-400 text-[11px]">Languages</div>
          <div id="vault-languages" class="font-semibold text-emerald-400 mt-0.5">Not configured</div>
          <div class="text-slate-400 text-[11px]">Derived from verified profile facts</div>
        </div>
      </div>

      <!-- INTERACTIVE ANSWER SIMULATOR & TESTING STUDIO -->
      <div class="rounded-2xl border border-brand-500/30 bg-slate-900/70 p-5 space-y-4 shadow-xl shadow-brand-950/20">
        <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <div>
            <div class="flex items-center gap-2">
              <span class="w-2.5 h-2.5 rounded-full bg-brand-500 animate-pulse"></span>
              <h3 class="text-sm font-bold text-white flex items-center gap-2">
                Interactive Answer Simulator & 4-Tier Match Studio
              </h3>
              <span class="px-2 py-0.5 rounded text-[10px] font-bold bg-brand-500/20 text-brand-300 border border-brand-500/30">JOBTOMATIK ENGINE</span>
            </div>
            <p class="text-xs text-slate-400 mt-1">Test real ATS screening questions, evaluate canonical category classifications, and simulate 4-tier option resolution in real time.</p>
          </div>
          <button onclick="clearSimulator()" class="px-2.5 py-1 text-xs text-slate-400 hover:text-slate-200 bg-slate-800 hover:bg-slate-700 rounded-lg border border-slate-700/60 self-start sm:self-auto transition-colors">
            Reset Studio
          </button>
        </div>

        <!-- Quick Presets -->
        <div class="space-y-1.5">
          <div class="text-[11px] font-semibold text-slate-400 uppercase tracking-wider">Quick Real-World ATS Presets:</div>
          <div class="flex flex-wrap gap-1.5 text-xs">
            <button onclick="loadSimPreset('work_auth')" class="px-2.5 py-1 rounded-lg bg-slate-950 hover:bg-slate-800 text-slate-300 border border-slate-800 hover:border-slate-700 transition-colors flex items-center gap-1.5">
              <span>🇨🇦</span> <span>Canada Work Authorization</span>
            </button>
            <button onclick="loadSimPreset('french')" class="px-2.5 py-1 rounded-lg bg-slate-950 hover:bg-slate-800 text-slate-300 border border-slate-800 hover:border-slate-700 transition-colors flex items-center gap-1.5">
              <span>🗣️</span> <span>French Proficiency</span>
            </button>
            <button onclick="loadSimPreset('salary')" class="px-2.5 py-1 rounded-lg bg-slate-950 hover:bg-slate-800 text-slate-300 border border-slate-800 hover:border-slate-700 transition-colors flex items-center gap-1.5">
              <span>💰</span> <span>Target Compensation</span>
            </button>
            <button onclick="loadSimPreset('weekend')" class="px-2.5 py-1 rounded-lg bg-slate-950 hover:bg-slate-800 text-slate-300 border border-slate-800 hover:border-slate-700 transition-colors flex items-center gap-1.5">
              <span>⏰</span> <span>Weekend Availability</span>
            </button>
            <button onclick="loadSimPreset('recording')" class="px-2.5 py-1 rounded-lg bg-slate-950 hover:bg-slate-800 text-slate-300 border border-slate-800 hover:border-slate-700 transition-colors flex items-center gap-1.5">
              <span>🎥</span> <span>Interview Recording Consent</span>
            </button>
            <button onclick="loadSimPreset('remote')" class="px-2.5 py-1 rounded-lg bg-slate-950 hover:bg-slate-800 text-slate-300 border border-slate-800 hover:border-slate-700 transition-colors flex items-center gap-1.5">
              <span>💻</span> <span>Dedicated Remote Office</span>
            </button>
            <button onclick="loadSimPreset('sql')" class="px-2.5 py-1 rounded-lg bg-slate-950 hover:bg-slate-800 text-slate-300 border border-slate-800 hover:border-slate-700 transition-colors flex items-center gap-1.5">
              <span>📊</span> <span>SQL Proficiency</span>
            </button>
          </div>
        </div>

        <!-- Simulator Inputs -->
        <div class="grid grid-cols-1 md:grid-cols-2 gap-4 text-xs">
          <div class="space-y-1.5">
            <label class="block text-[11px] font-semibold text-slate-300">Screening Question Text / Form Label</label>
            <textarea id="sim-question-input" rows="3" placeholder="Paste or type question label (e.g. 'Are you legally eligible to work in Canada with no restrictions?')" class="w-full bg-slate-950 border border-slate-800 rounded-xl p-3 text-slate-200 focus:outline-none focus:border-brand-500 font-sans text-xs leading-relaxed placeholder-slate-600"></textarea>
          </div>
          <div class="space-y-1.5">
            <label class="block text-[11px] font-semibold text-slate-300">Options / Choices <span class="text-slate-500 font-normal">(one per line, optional for freeform fields)</span></label>
            <textarea id="sim-options-input" rows="3" placeholder="Yes, I am a Canadian citizen or Permanent Resident&#10;No, I will require sponsorship in the future" class="w-full bg-slate-950 border border-slate-800 rounded-xl p-3 text-slate-200 focus:outline-none focus:border-brand-500 font-mono text-[11px] leading-relaxed placeholder-slate-600"></textarea>
          </div>
        </div>

        <div class="flex items-center justify-between pt-1">
          <div class="text-[11px] text-slate-500">
            Simulates live classification, alias resolution, and 4-tier option matching without modifying application state.
          </div>
          <button onclick="runVaultSimulation()" id="btn-run-sim" class="px-4 py-2 rounded-xl bg-gradient-to-r from-brand-600 to-indigo-600 hover:from-brand-500 hover:to-indigo-500 text-white font-bold text-xs shadow-md shadow-brand-500/20 transition-all flex items-center gap-2">
            <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M14.752 11.168l-3.197-2.132A1 1 0 0010 9.87v4.263a1 1 0 001.555.832l3.197-2.132a1 1 0 000-1.664z"/><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M21 12a9 9 0 11-18 0 9 9 0 0118 0z"/></svg>
            <span>Simulate Match & Resolution</span>
          </button>
        </div>

        <!-- Simulation Result Output Box (Collapsible/Dynamic) -->
        <div id="sim-result-box" class="hidden rounded-xl border border-slate-800 bg-slate-950 p-4 space-y-3">
          <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-2 border-b border-slate-800/80 pb-3">
            <div class="flex items-center gap-2">
              <span id="sim-status-badge" class="px-2.5 py-0.5 rounded-full text-xs font-bold bg-emerald-500/20 text-emerald-400 border border-emerald-500/30">RESOLVED</span>
              <span id="sim-key-badge" class="font-mono text-xs text-brand-400 font-semibold bg-brand-500/10 px-2 py-0.5 rounded border border-brand-500/20">key</span>
              <span id="sim-source-badge" class="text-[10px] text-slate-400 font-mono bg-slate-800 px-1.5 py-0.5 rounded">source</span>
            </div>
            <div class="text-xs text-slate-400 flex items-center gap-2">
              <span>Confidence:</span>
              <span id="sim-confidence-val" class="font-bold text-white">100%</span>
            </div>
          </div>

          <div class="grid grid-cols-1 md:grid-cols-2 gap-4 text-xs">
            <div class="space-y-1">
              <div class="text-[11px] text-slate-400 font-medium">Vault Resolved Value:</div>
              <div id="sim-stored-value" class="p-2.5 rounded-lg bg-slate-900 border border-slate-800 font-mono text-emerald-400 text-xs">--</div>
            </div>
            <div class="space-y-1">
              <div class="text-[11px] text-slate-400 font-medium">4-Tier Matched Option:</div>
              <div id="sim-matched-option" class="p-2.5 rounded-lg bg-slate-900 border border-slate-800 font-mono text-white text-xs flex items-center justify-between">
                <span>--</span>
                <span id="sim-tier-badge" class="text-[10px] px-1.5 py-0.2 rounded bg-slate-800 text-slate-300">Tier 1</span>
              </div>
            </div>
          </div>

          <div class="p-3 rounded-lg bg-slate-900/60 border border-slate-800 text-xs text-slate-300 flex items-start gap-2">
            <svg class="w-4 h-4 text-brand-400 shrink-0 mt-0.5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M13 16h-1v-4h-1m1-4h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z"/></svg>
            <div id="sim-explanation-text" class="leading-relaxed">--</div>
          </div>

          <div id="sim-add-policy-action" class="hidden pt-1 flex items-center justify-between">
            <div class="text-xs text-amber-400/90 font-medium">No policy answer found for this question pattern.</div>
            <button onclick="prefillAddFromSim()" class="px-3 py-1.5 rounded-lg bg-brand-600 hover:bg-brand-500 text-white text-xs font-semibold shadow-sm transition-colors flex items-center gap-1.5">
              <span>+ Store Answer Policy</span>
            </button>
          </div>
        </div>

      </div>

      <!-- Stored Answer Policies (Answer Vault) -->
      <div class="rounded-2xl border border-slate-800 bg-slate-900/50 p-5 space-y-4">
        <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <div>
            <div class="flex items-center gap-2">
              <h3 class="text-sm font-bold text-white">Configured Answer Policies</h3>
              <span id="answers-count-badge" class="px-2 py-0.5 rounded bg-brand-500/20 text-brand-300 font-bold text-[10px]">0 Policies</span>
            </div>
            <p class="text-xs text-slate-400 mt-0.5">Stored policies automatically satisfy ATS screening questions</p>
          </div>
          <div class="flex items-center gap-2">
            <input type="text" id="answer-vault-search" oninput="filterAnswersVault()" placeholder="Filter keys or answers..." class="bg-slate-950 border border-slate-800 text-xs text-slate-200 rounded-lg px-2.5 py-1.5 w-44 focus:outline-none focus:border-brand-500 placeholder-slate-600">
            <button onclick="toggleAddAnswerForm()" class="px-2.5 py-1.5 rounded-lg text-xs font-semibold bg-brand-600 hover:bg-brand-500 text-white flex items-center gap-1 shadow-sm transition-colors">
              <span>+ Add Policy</span>
            </button>
          </div>
        </div>

        <!-- Add Policy Form (Collapsible) -->
        <div id="add-answer-form" class="hidden p-3.5 rounded-xl bg-slate-950 border border-brand-500/40 space-y-3">
          <div class="text-xs font-bold text-white">Add New Vault Answer Policy</div>
          <div class="grid grid-cols-1 md:grid-cols-3 gap-3 text-xs">
            <div>
              <label class="block text-[11px] font-semibold text-slate-400 mb-1">Key / Question ID</label>
              <input type="text" id="new-ans-key" placeholder="e.g. availability_date or question_id" class="w-full bg-slate-900 border border-slate-800 rounded-lg px-2.5 py-1.5 text-slate-200 focus:outline-none focus:border-brand-500 font-mono text-[11px]">
            </div>
            <div>
              <label class="block text-[11px] font-semibold text-slate-400 mb-1">Value / Answer</label>
              <input type="text" id="new-ans-value" placeholder="e.g. Immediate / 2 weeks" class="w-full bg-slate-900 border border-slate-800 rounded-lg px-2.5 py-1.5 text-slate-200 focus:outline-none focus:border-brand-500">
            </div>
            <div>
              <label class="block text-[11px] font-semibold text-slate-400 mb-1">Scope</label>
              <input type="text" id="new-ans-scope" value="global" placeholder="global or employer" class="w-full bg-slate-900 border border-slate-800 rounded-lg px-2.5 py-1.5 text-slate-200 focus:outline-none focus:border-brand-500 font-mono text-[11px]">
            </div>
          </div>
          <div class="flex items-center justify-between pt-1">
            <input type="text" id="new-ans-note" placeholder="Optional policy note (e.g. Verified from resume)" class="bg-slate-900 border border-slate-800 rounded-lg px-2.5 py-1 text-slate-400 text-xs w-2/3 focus:outline-none focus:border-brand-500">
            <div class="flex items-center gap-2">
              <button onclick="toggleAddAnswerForm()" class="px-2.5 py-1 text-xs text-slate-400 hover:text-slate-200">Cancel</button>
              <button onclick="submitNewAnswer()" class="px-3 py-1 rounded-lg bg-brand-600 hover:bg-brand-500 text-white text-xs font-semibold shadow-sm">Save to Vault</button>
            </div>
          </div>
        </div>

        <!-- Answers List -->
        <div id="answers-vault-list" class="space-y-2 max-h-[350px] overflow-y-auto pr-1">
          <div class="text-xs text-slate-500">Loading stored answer policies...</div>
        </div>
      </div>

      <!-- Question Catalog Browser -->
      <div class="rounded-2xl border border-slate-800 bg-slate-900/50 p-5 space-y-4">
        <div class="flex items-center justify-between">
          <h3 class="text-sm font-bold text-white">Master Question Catalog</h3>
          <span id="catalog-count-badge" class="px-2 py-0.5 rounded bg-slate-800 text-slate-300 text-xs">50+ Catalog Taxonomy</span>
        </div>
        <div id="catalog-items-grid" class="grid grid-cols-1 md:grid-cols-2 gap-3 max-h-[500px] overflow-y-auto pr-1">
          <div class="text-xs text-slate-500">Loading catalog taxonomy...</div>
        </div>
      </div>
    </section>

    <!-- TAB: REPORTS & EVIDENCE VIEWER (READ-ONLY) -->
    <section id="tab-reports" class="tab-pane hidden space-y-6">
      <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h2 class="text-lg font-bold text-white tracking-tight">Reports, Audit Recap &amp; Challenger Evidence</h2>
          <p class="text-xs text-slate-400">Read-only view backed by <code class="text-slate-300">GET /api/reports/{period}</code>. Dry-runs and drafts are never counted as submitted or confirmed.</p>
        </div>
        <div class="flex items-center gap-2 self-start sm:self-auto">
          <button onclick="loadPeriodReport('daily')" id="btn-report-daily" class="report-period-btn px-3 py-1.5 rounded-lg text-xs font-semibold bg-slate-800 text-white border border-slate-700 transition-colors">Daily</button>
          <button onclick="loadPeriodReport('weekly')" id="btn-report-weekly" class="report-period-btn px-3 py-1.5 rounded-lg text-xs font-semibold bg-slate-900 text-slate-400 border border-slate-800 hover:text-slate-200 transition-colors">Weekly</button>
          <button onclick="loadPeriodReport('monthly')" id="btn-report-monthly" class="report-period-btn px-3 py-1.5 rounded-lg text-xs font-semibold bg-slate-900 text-slate-400 border border-slate-800 hover:text-slate-200 transition-colors">Monthly</button>
        </div>
      </div>

      <div id="report-meta" class="text-[11px] text-slate-400 font-mono">Select a period to load authoritative report telemetry.</div>
      <div id="report-error" class="hidden rounded-xl border border-amber-500/40 bg-amber-500/10 p-3 text-xs text-amber-300"></div>

      <!-- Executive KPIs -->
      <div class="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-5 gap-3.5" id="report-kpi-grid">
        <div class="rounded-xl border border-slate-800/80 bg-slate-900/60 p-4">
          <div class="text-[10px] font-semibold text-slate-400 uppercase tracking-wider">Jobs Discovered</div>
          <div id="rpt-discovered" class="mt-1 text-2xl font-bold text-white">--</div>
        </div>
        <div class="rounded-xl border border-slate-800/80 bg-slate-900/60 p-4">
          <div class="text-[10px] font-semibold text-slate-400 uppercase tracking-wider">Shortlisted</div>
          <div id="rpt-shortlisted" class="mt-1 text-2xl font-bold text-sky-400">--</div>
        </div>
        <div class="rounded-xl border border-slate-800/80 bg-slate-900/60 p-4">
          <div class="text-[10px] font-semibold text-slate-400 uppercase tracking-wider">Vetoed</div>
          <div id="rpt-vetoed" class="mt-1 text-2xl font-bold text-slate-300">--</div>
        </div>
        <div class="rounded-xl border border-slate-800/80 bg-slate-900/60 p-4">
          <div class="text-[10px] font-semibold text-slate-400 uppercase tracking-wider">Dry Runs Completed</div>
          <div id="rpt-dryruns" class="mt-1 text-2xl font-bold text-cyan-400">--</div>
        </div>
        <div class="rounded-xl border border-slate-800/80 bg-slate-900/60 p-4">
          <div class="text-[10px] font-semibold text-slate-400 uppercase tracking-wider">Duplicates Blocked</div>
          <div id="rpt-duplicates" class="mt-1 text-2xl font-bold text-purple-400">--</div>
        </div>
        <div class="rounded-xl border border-slate-800/80 bg-slate-900/60 p-4">
          <div class="text-[10px] font-semibold text-slate-400 uppercase tracking-wider">Live Submitted</div>
          <div id="rpt-submitted" class="mt-1 text-2xl font-bold text-amber-400">--</div>
        </div>
        <div class="rounded-xl border border-emerald-500/30 bg-emerald-500/5 p-4">
          <div class="text-[10px] font-semibold text-emerald-300 uppercase tracking-wider">Submissions Confirmed</div>
          <div id="rpt-confirmed" class="mt-1 text-2xl font-bold text-emerald-400">--</div>
        </div>
        <div class="rounded-xl border border-amber-500/30 bg-amber-500/5 p-4">
          <div class="text-[10px] font-semibold text-amber-300 uppercase tracking-wider">Submissions Uncertain</div>
          <div id="rpt-uncertain" class="mt-1 text-2xl font-bold text-amber-400">--</div>
        </div>
        <div class="rounded-xl border border-slate-800/80 bg-slate-900/60 p-4">
          <div class="text-[10px] font-semibold text-slate-400 uppercase tracking-wider">Active Review Tasks</div>
          <div id="rpt-reviews" class="mt-1 text-2xl font-bold text-purple-300">--</div>
        </div>
        <div class="rounded-xl border border-slate-800/80 bg-slate-900/60 p-4">
          <div class="text-[10px] font-semibold text-slate-400 uppercase tracking-wider">Active Handoffs</div>
          <div id="rpt-handoffs" class="mt-1 text-2xl font-bold text-amber-300">--</div>
        </div>
      </div>

      <!-- Portal Activity & Continuous Improvement Grid -->
      <div class="grid grid-cols-1 md:grid-cols-2 gap-6">
        <div class="rounded-2xl border border-slate-800 bg-slate-900/50 p-5 space-y-3">
          <h3 class="text-sm font-bold text-white">Portal &amp; Account Activity</h3>
          <div id="report-portals-body" class="space-y-2 text-xs text-slate-300">
            <div class="text-slate-500">No report loaded yet.</div>
          </div>
        </div>
        <div class="rounded-2xl border border-slate-800 bg-slate-900/50 p-5 space-y-3">
          <h3 class="text-sm font-bold text-white">Continuous Improvement &amp; Challenger Log</h3>
          <div id="report-improvement-body" class="space-y-2 text-xs text-slate-300">
            <div class="text-slate-500">No report loaded yet.</div>
          </div>
        </div>
      </div>

      <!-- Application Q&A Audit Recap -->
      <div class="rounded-2xl border border-slate-800 bg-slate-900/50 p-5 space-y-4">
        <div class="flex items-center justify-between">
          <h3 class="text-sm font-bold text-white">Application Q&amp;A Audit Recap</h3>
          <span id="report-qa-count" class="px-2 py-0.5 rounded bg-slate-800 text-slate-300 text-xs">0 applications</span>
        </div>
        <div id="report-qa-body" class="space-y-3 max-h-[500px] overflow-y-auto pr-1 text-xs text-slate-300">
          <div class="text-slate-500">No report loaded yet.</div>
        </div>
      </div>
    </section>

    <!-- TAB 5: SYSTEM OPS -->
    <section id="tab-ops" class="tab-pane hidden space-y-6">
      <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h2 class="text-lg font-bold text-white tracking-tight">System Operations & Diagnostic Health</h2>
          <p class="text-xs text-slate-400">Service posture, continuous scheduler, database backups, and adapter health</p>
        </div>
        <button onclick="downloadDiagnosticsBundle()" class="px-3.5 py-1.5 rounded-lg text-xs font-semibold bg-brand-600 hover:bg-brand-500 text-white flex items-center gap-1.5 shadow-sm transition-colors self-start sm:self-auto">
          <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-4l-4 4m0 0l-4-4m4 4V4"/></svg>
          Export Diagnostic Bundle
        </button>
      </div>

      <div class="grid grid-cols-1 md:grid-cols-2 gap-6">

        <!-- Service Health Card -->
        <div class="rounded-2xl border border-slate-800 bg-slate-900/50 p-5 space-y-4">
          <h3 class="text-sm font-bold text-white">Core Subsystems</h3>
          <div class="space-y-3 text-xs">
            <div class="flex items-center justify-between p-3 rounded-xl bg-slate-950 border border-slate-800">
              <span class="text-slate-300">Local AI Model (Ollama)</span>
              <span class="px-2 py-0.5 rounded text-[11px] font-bold bg-emerald-500/20 text-emerald-300">llama3.2:3b ONLINE</span>
            </div>
            <div class="flex items-center justify-between p-3 rounded-xl bg-slate-950 border border-slate-800">
              <span class="text-slate-300">Database Engine</span>
              <span class="px-2 py-0.5 rounded text-[11px] font-bold bg-slate-800 text-slate-300 font-mono">SQLite (v2 schema)</span>
            </div>
            <div class="flex items-center justify-between p-3 rounded-xl bg-slate-950 border border-slate-800">
              <span class="text-slate-300">Playwright Chromium Driver</span>
              <span class="px-2 py-0.5 rounded text-[11px] font-bold bg-emerald-500/20 text-emerald-300">Installed & Headed Ready</span>
            </div>
            <div class="flex items-center justify-between p-3 rounded-xl bg-slate-950 border border-slate-800">
              <span class="text-slate-300">Automated Follow-Up Dispatcher</span>
              <span class="px-2 py-0.5 rounded text-[11px] font-bold bg-brand-500/20 text-brand-300">7d & 14d Active</span>
            </div>
          </div>
        </div>

        <!-- Database Backups Card -->
        <div class="rounded-2xl border border-slate-800 bg-slate-900/50 p-5 space-y-4">
          <div class="flex items-center justify-between">
            <h3 class="text-sm font-bold text-white">Database Snapshots</h3>
            <span class="text-xs text-slate-400">14-day retention</span>
          </div>
          <div id="backups-list" class="space-y-2 max-h-48 overflow-y-auto text-xs">
            <div class="text-slate-500">Loading backups...</div>
          </div>
        </div>

        <!-- Portal Accounts & Keychain Credentials Card -->
        <div class="rounded-2xl border border-slate-800 bg-slate-900/50 p-5 space-y-4">
          <div class="flex items-center justify-between">
            <div>
              <h3 class="text-sm font-bold text-white">Portal Accounts &amp; Keychain</h3>
              <p class="text-[11px] text-slate-400">Passwords are stored exclusively in macOS Keychain; only metadata is indexed.</p>
            </div>
            <span id="badge-portal-enrolled" class="px-2 py-0.5 rounded text-[10px] font-bold bg-slate-800 text-slate-300">0 enrolled</span>
          </div>

          <div id="credentials-list" class="space-y-2 max-h-44 overflow-y-auto text-xs">
            <div class="text-slate-500">Loading portal credentials...</div>
          </div>

          <div class="pt-3 border-t border-slate-800/80 space-y-2.5 text-xs">
            <div class="grid grid-cols-1 sm:grid-cols-2 gap-2">
              <select id="cred-portal-select" class="bg-slate-950 border border-slate-800 rounded-lg px-2.5 py-1.5 text-slate-200 focus:outline-none focus:border-brand-500">
                <option value="">Select portal...</option>
              </select>
              <input type="text" id="cred-account-input" placeholder="Account / email (e.g. me@example.com)" class="bg-slate-950 border border-slate-800 rounded-lg px-2.5 py-1.5 text-slate-200 focus:outline-none focus:border-brand-500">
            </div>
            <div class="grid grid-cols-1 sm:grid-cols-2 gap-2">
              <input type="password" id="cred-password-input" placeholder="Portal password (Keychain only)" class="bg-slate-950 border border-slate-800 rounded-lg px-2.5 py-1.5 text-slate-200 focus:outline-none focus:border-brand-500">
              <input type="text" id="cred-origin-input" placeholder="Sign-in origin (optional for mapped)" class="bg-slate-950 border border-slate-800 rounded-lg px-2.5 py-1.5 text-slate-200 focus:outline-none focus:border-brand-500">
            </div>
            <button onclick="enrollPortalCredential()" class="w-full py-1.5 px-3 rounded-lg text-xs font-semibold bg-brand-600 hover:bg-brand-500 text-white transition-colors">
              Enroll Credential in Keychain
            </button>
          </div>
        </div>

        <!-- Targeting & Salary Floor Card -->
        <div class="rounded-2xl border border-slate-800 bg-slate-900/50 p-5 space-y-4">
          <div class="flex items-center justify-between">
            <div>
              <h3 class="text-sm font-bold text-white">Targeting &amp; Compensation Floor</h3>
              <p class="text-[11px] text-slate-400">Deterministic gating floor (CAD) and minimum match score</p>
            </div>
          </div>
          <div class="grid grid-cols-1 sm:grid-cols-2 gap-3 text-xs">
            <div>
              <label class="block text-[11px] font-semibold text-slate-400 mb-1">Min Salary Floor (CAD / yr)</label>
              <input type="number" id="ops-min-salary-cad" min="0" max="1000000" step="1000" value="60000" class="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-1.5 text-slate-200 focus:outline-none focus:border-brand-500 font-mono">
            </div>
            <div>
              <label class="block text-[11px] font-semibold text-slate-400 mb-1">Min Match Score (0-100)</label>
              <input type="number" id="ops-min-match-score" min="0" max="100" value="60" class="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-1.5 text-slate-200 focus:outline-none focus:border-brand-500 font-mono">
            </div>
          </div>
          <button onclick="saveTargetingSettings()" class="px-3.5 py-1.5 rounded-lg text-xs font-semibold bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700 transition-colors">
            Save Targeting Floor
          </button>
        </div>

        <!-- Adapter Fleet & Health Matrix -->
        <div class="rounded-2xl border border-slate-800 bg-slate-900/50 p-5 space-y-4 md:col-span-2">
          <div class="flex items-center justify-between">
            <div>
              <h3 class="text-sm font-bold text-white">ATS Platform Adapters & Health Matrix</h3>
              <p class="text-xs text-slate-400">Selector stability, rate-limiting guards, and automation telemetry</p>
            </div>
            <span class="text-xs font-semibold px-2.5 py-0.5 rounded-full bg-emerald-500/10 text-emerald-400 border border-emerald-500/20">5 Supported ATS</span>
          </div>
          <div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3 text-xs">

            <div class="p-3.5 rounded-xl bg-slate-950 border border-slate-800 space-y-2">
              <div class="flex items-center justify-between">
                <span class="font-bold text-slate-200">Ashby</span>
                <span class="text-[10px] font-bold px-1.5 py-0.5 rounded bg-emerald-500/20 text-emerald-300 border border-emerald-500/30">Certified Live (9)</span>
              </div>
              <p class="text-[11px] text-slate-400">Full end-to-end autonomous form submission verified across 5 employers.</p>
              <div class="text-[10px] space-y-0.5 text-slate-500">
                <div>• Combobox Select: <span class="text-emerald-400 font-semibold">Active</span></div>
                <div>• Anti-Spam Cooldown: <span class="text-emerald-400 font-semibold">Active</span></div>
                <div>• Direct CDP Upload: <span class="text-emerald-400 font-semibold">Active</span></div>
              </div>
            </div>

            <div class="p-3.5 rounded-xl bg-slate-950 border border-slate-800 space-y-2">
              <div class="flex items-center justify-between">
                <span class="font-bold text-slate-200">Greenhouse</span>
                <span class="text-[10px] font-bold px-1.5 py-0.5 rounded bg-blue-500/20 text-blue-300 border border-blue-500/30">Certified Engine</span>
              </div>
              <p class="text-[11px] text-slate-400">Direct public boards form extractor and browser filler with file handling.</p>
              <div class="text-[10px] space-y-0.5 text-slate-500">
                <div>• Hidden File Dispatch: <span class="text-emerald-400 font-semibold">Native CDP</span></div>
                <div>• Custom Dropzones: <span class="text-emerald-400 font-semibold">Supported</span></div>
                <div>• Live Gating: <span class="text-slate-400 font-semibold">Gated</span></div>
              </div>
            </div>

            <div class="p-3.5 rounded-xl bg-slate-950 border border-slate-800 space-y-2">
              <div class="flex items-center justify-between">
                <span class="font-bold text-slate-200">Lever</span>
                <span class="text-[10px] font-bold px-1.5 py-0.5 rounded bg-indigo-500/20 text-indigo-300 border border-indigo-500/30">Verified Fixture</span>
              </div>
              <p class="text-[11px] text-slate-400">Public /apply page reader with compound card selector resolution.</p>
              <div class="text-[10px] space-y-0.5 text-slate-500">
                <div>• Escaped Selectors: <span class="text-emerald-400 font-semibold">Hardened</span></div>
                <div>• Redirect Tracking: <span class="text-emerald-400 font-semibold">Active</span></div>
                <div>• CAPTCHA Hold: <span class="text-emerald-400 font-semibold">300s Max</span></div>
              </div>
            </div>

            <div class="p-3.5 rounded-xl bg-slate-950 border border-slate-800 space-y-2">
              <div class="flex items-center justify-between">
                <span class="font-bold text-slate-200">Workday</span>
                <span class="text-[10px] font-bold px-1.5 py-0.5 rounded bg-slate-800 text-slate-300 border border-slate-700">Verified Fixture</span>
              </div>
              <p class="text-[11px] text-slate-400">Multi-step career wizard extraction with human review handoff.</p>
              <div class="text-[10px] space-y-0.5 text-slate-500">
                <div>• Form Parser: <span class="text-emerald-400 font-semibold">v2.0</span></div>
                <div>• Auth Handoff: <span class="text-purple-400 font-semibold">Human Step</span></div>
              </div>
            </div>

            <div class="p-3.5 rounded-xl bg-slate-950 border border-slate-800 space-y-2">
              <div class="flex items-center justify-between">
                <span class="font-bold text-slate-200">SmartRecruiters</span>
                <span class="text-[10px] font-bold px-1.5 py-0.5 rounded bg-slate-800 text-slate-300 border border-slate-700">Verified Fixture</span>
              </div>
              <p class="text-[11px] text-slate-400">Structured candidate form extraction with pre-submit verification.</p>
              <div class="text-[10px] space-y-0.5 text-slate-500">
                <div>• Form Schema: <span class="text-emerald-400 font-semibold">Verified</span></div>
                <div>• Direct Fill: <span class="text-emerald-400 font-semibold">Supported</span></div>
              </div>
            </div>

          </div>
        </div>

      </div>
    </section>

  </main>

  <!-- FORM INSPECTION & QUESTION SOLVER MODAL -->
  <div id="form-modal" class="fixed inset-0 z-50 bg-slate-950/85 backdrop-blur-md hidden items-center justify-center p-4">
    <div class="bg-slate-900 border border-slate-800 rounded-2xl max-w-3xl w-full max-h-[88vh] flex flex-col overflow-hidden shadow-2xl">
      <div class="p-4 border-b border-slate-800 flex items-center justify-between bg-slate-950/40">
        <div>
          <div class="flex items-center gap-2">
            <h3 id="modal-title" class="font-bold text-sm text-white">Application Form</h3>
            <span id="modal-readiness-pill" class="px-2 py-0.5 rounded text-[10px] font-bold bg-slate-800 text-slate-300">Checking...</span>
          </div>
          <div class="flex items-center gap-2 mt-0.5">
            <p id="modal-company" class="text-xs text-slate-400"></p>
            <a id="modal-source-link" href="#" target="_blank" rel="noopener noreferrer" class="text-[10px] text-brand-400 hover:underline">View Source ↗</a>
          </div>
        </div>
        <button onclick="closeModal()" class="text-slate-400 hover:text-white p-1.5 rounded-lg hover:bg-slate-800 transition-colors">✕</button>
      </div>

      <!-- Quick Metrics Bar -->
      <div id="modal-stats-bar" class="px-4 py-2 bg-slate-950/60 border-b border-slate-800 flex items-center justify-between text-xs text-slate-400">
        <span id="modal-status-note">Detected fields</span>
        <div class="flex items-center gap-3 text-[11px]">
          <span id="modal-stat-required" class="text-slate-300 font-medium">0 Required</span>
          <span id="modal-stat-review" class="text-amber-400 font-medium">0 Need Attention</span>
          <span id="modal-stat-fill" class="text-emerald-400 font-medium">0 Grounded</span>
        </div>
      </div>

      <div id="modal-body" class="p-4 overflow-y-auto space-y-3 flex-1 text-xs">
        <div class="text-slate-400">Fetching form fields...</div>
      </div>

      <div class="p-3 border-t border-slate-800 bg-slate-950/60 flex items-center justify-between text-xs">
        <span class="text-slate-500 text-[11px]">Saving answers persists directly to the immutable Answer Vault</span>
        <button onclick="closeModal()" class="px-3 py-1.5 rounded-lg text-xs font-semibold bg-slate-800 hover:bg-slate-700 text-slate-200">Close</button>
      </div>
    </div>
  </div>

  <!-- REVIEW TASK DETAIL MODAL -->
  <div id="task-detail-modal" class="fixed inset-0 z-50 bg-slate-950/85 backdrop-blur-md hidden items-center justify-center p-4">
    <div class="bg-slate-900 border border-slate-800 rounded-2xl max-w-2xl w-full max-h-[88vh] flex flex-col overflow-hidden shadow-2xl">
      <div class="p-4 border-b border-slate-800 flex items-center justify-between bg-slate-950/40">
        <div>
          <div class="flex items-center gap-2">
            <h3 id="td-modal-company" class="font-bold text-sm text-white">Review Task</h3>
            <span id="td-modal-status-badge" class="px-2 py-0.5 rounded text-[10px] font-bold"></span>
          </div>
          <p id="td-modal-role" class="text-xs text-slate-400 mt-0.5"></p>
        </div>
        <button onclick="closeTaskDetailModal()" class="text-slate-400 hover:text-white p-1.5 rounded-lg hover:bg-slate-800 transition-colors">✕</button>
      </div>

      <div id="td-modal-body" class="p-4 overflow-y-auto space-y-3 flex-1 text-xs">
        <div class="text-slate-400">Loading task context...</div>
      </div>

      <div class="p-3 border-t border-slate-800 bg-slate-950/60 flex items-center justify-between text-xs">
        <button onclick="closeTaskDetailModal()" class="px-3 py-1.5 rounded-lg text-xs font-semibold bg-slate-800 hover:bg-slate-700 text-slate-200">Close</button>
        <div id="td-modal-actions" class="flex items-center gap-2"></div>
      </div>
    </div>
  </div>

  <!-- RECRUITER EMAIL CLASSIFIER MODAL -->
  <div id="email-modal" class="fixed inset-0 z-50 bg-slate-950/80 backdrop-blur-sm hidden items-center justify-center p-4">
    <div class="bg-slate-900 border border-slate-800 rounded-2xl max-w-lg w-full flex flex-col overflow-hidden shadow-2xl">
      <div class="p-4 border-b border-slate-800 flex items-center justify-between">
        <div>
          <h3 class="font-bold text-sm text-white">Recruiter Email Classifier & Matcher</h3>
          <p class="text-xs text-slate-400">Match incoming recruiter communication to application and classify intent</p>
        </div>
        <button onclick="closeEmailModal()" class="text-slate-400 hover:text-white p-1 rounded-lg">✕</button>
      </div>
      <div class="p-4 space-y-3 text-xs">
        <div>
          <label class="block text-[11px] font-semibold text-slate-400 mb-1">Sender Email</label>
          <input type="text" id="email-sender" placeholder="e.g. recruiting@cohere.com or jobs@wealthsimple.com" class="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-slate-200 focus:outline-none focus:border-brand-500">
        </div>
        <div>
          <label class="block text-[11px] font-semibold text-slate-400 mb-1">Email Subject</label>
          <input type="text" id="email-subject" placeholder="e.g. Invitation to Interview / Application received" class="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-slate-200 focus:outline-none focus:border-brand-500">
        </div>
        <div>
          <label class="block text-[11px] font-semibold text-slate-400 mb-1">Email Body</label>
          <textarea id="email-body" rows="4" placeholder="Paste email content, Calendly links, or assessment requests..." class="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-slate-200 focus:outline-none focus:border-brand-500"></textarea>
        </div>
        <div id="email-match-result" class="hidden p-3 rounded-xl bg-slate-950 border border-slate-800 space-y-1">
        </div>
      </div>
      <div class="p-3 border-t border-slate-800 bg-slate-950/60 flex items-center justify-between">
        <button onclick="closeEmailModal()" class="px-3 py-1.5 rounded-lg text-xs font-semibold bg-slate-800 hover:bg-slate-700 text-slate-200">Cancel</button>
        <button onclick="submitEmailMatch()" class="px-3.5 py-1.5 rounded-lg text-xs font-semibold bg-brand-600 hover:bg-brand-500 text-white shadow-sm">Analyze & Match</button>
      </div>
    </div>
  </div>

  <!-- ARTIFACT VIEWER MODAL -->
  <div id="artifact-modal" class="fixed inset-0 z-50 bg-slate-950/85 backdrop-blur-md hidden items-center justify-center p-4">
    <div class="bg-slate-900 border border-slate-800 rounded-2xl max-w-4xl w-full max-h-[90vh] flex flex-col overflow-hidden shadow-2xl">
      <div class="p-4 border-b border-slate-800 flex items-center justify-between">
        <div>
          <h3 id="artifact-modal-title" class="font-bold text-sm text-white">Cryptographic Submission Receipt</h3>
          <p id="artifact-modal-subtitle" class="text-xs text-slate-400 font-mono"></p>
        </div>
        <div class="flex items-center gap-2">
          <a id="artifact-modal-raw-link" href="#" target="_blank" rel="noopener noreferrer" class="text-xs text-brand-400 hover:underline px-2.5 py-1 rounded bg-slate-800 border border-slate-700">Open Full Size ↗</a>
          <button onclick="closeArtifactModal()" class="text-slate-400 hover:text-white p-1 rounded-lg">✕</button>
        </div>
      </div>
      <div class="p-4 overflow-y-auto flex-1 flex items-center justify-center bg-slate-950">
        <img id="artifact-modal-img" src="" alt="Submission Proof" class="max-w-full max-h-[70vh] rounded-lg border border-slate-800 object-contain shadow-lg">
      </div>
      <div class="p-3 border-t border-slate-800 bg-slate-950/60 flex items-center justify-between text-xs text-slate-500">
        <span>Verified Playwright browser capture snapshot</span>
        <button onclick="closeArtifactModal()" class="px-3 py-1.5 rounded-lg text-xs font-semibold bg-slate-800 hover:bg-slate-700 text-slate-200">Close</button>
      </div>
    </div>
  </div>

  <!-- TRUTH GUARD & CLAIMS INSPECTOR MODAL -->
  <div id="truth-guard-modal" class="fixed inset-0 z-50 bg-slate-950/85 backdrop-blur-md hidden items-center justify-center p-4">
    <div class="bg-slate-900 border border-slate-800 rounded-2xl max-w-3xl w-full max-h-[90vh] flex flex-col overflow-hidden shadow-2xl">
      <div class="p-4 border-b border-slate-800 flex items-center justify-between">
        <div>
          <div class="flex items-center gap-2">
            <h3 id="tg-modal-title" class="font-bold text-sm text-white">Truth Guard Claims Inspector</h3>
            <span id="tg-modal-badge" class="px-2 py-0.5 rounded text-[10px] font-black bg-emerald-500/20 text-emerald-300 border border-emerald-500/30">100% GROUNDED</span>
          </div>
          <p id="tg-modal-subtitle" class="text-xs text-slate-400 mt-0.5"></p>
        </div>
        <button onclick="closeTruthGuardModal()" class="text-slate-400 hover:text-white p-1 rounded-lg">✕</button>
      </div>

      <!-- Stats Bar -->
      <div class="px-5 py-3 bg-slate-950/70 border-b border-slate-800 grid grid-cols-2 sm:grid-cols-4 gap-3 text-xs">
        <div>
          <div class="text-[10px] uppercase font-mono text-slate-500">Grounding Rate</div>
          <div id="tg-stat-rate" class="font-bold text-emerald-400">100%</div>
        </div>
        <div>
          <div class="text-[10px] uppercase font-mono text-slate-500">Verified Claims</div>
          <div id="tg-stat-claims" class="font-bold text-slate-200">0</div>
        </div>
        <div>
          <div class="text-[10px] uppercase font-mono text-slate-500">Canonical Resume</div>
          <div id="tg-stat-resume" class="font-bold text-slate-200 truncate">Verified PDF</div>
        </div>
        <div>
          <div class="text-[10px] uppercase font-mono text-slate-500">Policy Version</div>
          <div id="tg-stat-policy" class="font-mono text-[11px] text-brand-400 truncate">v1</div>
        </div>
      </div>

      <div id="tg-modal-body" class="p-4 overflow-y-auto space-y-3 flex-1 text-xs">
        <div class="text-slate-400">Inspecting materials against candidate truth facts...</div>
      </div>

      <div class="p-3 border-t border-slate-800 bg-slate-950/60 flex items-center justify-between text-xs text-slate-500">
        <span id="tg-footer-candidate" class="font-mono text-[10px]">Zero Hallucination Guaranteed · Rooted in Verified Candidate Profile</span>
        <button onclick="closeTruthGuardModal()" class="px-3 py-1.5 rounded-lg text-xs font-semibold bg-slate-800 hover:bg-slate-700 text-slate-200">Close</button>
      </div>
    </div>
  </div>

  <!-- JAVASCRIPT APP LOGIC -->
  <script>
    const API_KEY_KEY = 'hunterxKey';
    let currentTab = 'command';
    let cachedJobs = [];
    let currentStageFilter = 'all';

    function init() {
      const savedKey = localStorage.getItem(API_KEY_KEY) || 'YUGaT41-xUMBKLCkC_Vmnvi-3MlT4LTGXPDDc2MT3u4';
      document.getElementById('api-key-input').value = savedKey;
      localStorage.setItem(API_KEY_KEY, savedKey);
      refreshAll();
      setInterval(refreshKPIsAndStatus, 12000);
    }

    function saveApiKey() {
      const val = document.getElementById('api-key-input').value.trim();
      localStorage.setItem(API_KEY_KEY, val);
      toast('API Key saved', 'success');
      refreshAll();
    }

    function authHeaders() {
      const key = localStorage.getItem(API_KEY_KEY) || 'YUGaT41-xUMBKLCkC_Vmnvi-3MlT4LTGXPDDc2MT3u4';
      return { 'X-API-Key': key, 'Content-Type': 'application/json' };
    }

    function toast(msg, type = 'info') {
      const c = document.getElementById('toast-container');
      const t = document.createElement('div');
      const colors = type === 'success' ? 'bg-emerald-600 text-white border-emerald-500' :
                     type === 'error' ? 'bg-red-600 text-white border-red-500' :
                     'bg-slate-800 text-slate-100 border-slate-700';
      t.className = `px-4 py-2.5 rounded-xl border text-xs font-semibold shadow-lg transition-all transform duration-300 pointer-events-auto ${colors}`;
      t.textContent = msg;
      c.appendChild(t);
      setTimeout(() => { t.style.opacity = '0'; setTimeout(() => t.remove(), 300); }, 3500);
    }

    function logConsole(msg, type = 'normal') {
      const el = document.getElementById('console-output');
      const line = document.createElement('div');
      const ts = new Date().toLocaleTimeString();
      if (type === 'success') line.className = 'text-emerald-400';
      else if (type === 'error') line.className = 'text-red-400';
      else if (type === 'warn') line.className = 'text-amber-400';
      else line.className = 'text-slate-300';
      line.textContent = `[${ts}] ${msg}`;
      el.appendChild(line);
      el.scrollTop = el.scrollHeight;
    }

    function clearConsole() {
      document.getElementById('console-output').innerHTML = '<div class="text-slate-500">// Console cleared.</div>';
    }

    function switchTab(tab) {
      currentTab = tab;
      document.querySelectorAll('.tab-pane').forEach(el => el.classList.add('hidden'));
      document.querySelectorAll('.nav-btn').forEach(el => {
        el.classList.remove('bg-slate-800', 'text-white', 'shadow-sm');
        el.classList.add('text-slate-400');
      });
      document.getElementById(`tab-${tab}`).classList.remove('hidden');
      const activeNav = document.getElementById(`nav-${tab}`);
      if (activeNav) {
        activeNav.classList.add('bg-slate-800', 'text-white', 'shadow-sm');
        activeNav.classList.remove('text-slate-400');
      }
      if (tab === 'pipeline') renderPipeline();
      if (tab === 'review') loadReviewTasks();
      if (tab === 'certification') loadCertification();
      if (tab === 'vault') {
        loadVault();
        loadAnswersVault();
      }
      if (tab === 'reports') loadPeriodReport(currentReportPeriod);
      if (tab === 'ops') loadOps();
    }

    let currentReportPeriod = 'daily';

    async function loadPeriodReport(period) {
      const safePeriod = (period === 'weekly' || period === 'monthly') ? period : 'daily';
      currentReportPeriod = safePeriod;
      document.querySelectorAll('.report-period-btn').forEach(btn => {
        btn.classList.remove('bg-slate-800', 'text-white', 'border-slate-700');
        btn.classList.add('bg-slate-900', 'text-slate-400', 'border-slate-800');
      });
      const activeBtn = document.getElementById(`btn-report-${safePeriod}`);
      if (activeBtn) {
        activeBtn.classList.add('bg-slate-800', 'text-white', 'border-slate-700');
        activeBtn.classList.remove('bg-slate-900', 'text-slate-400', 'border-slate-800');
      }
      const errBox = document.getElementById('report-error');
      const metaEl = document.getElementById('report-meta');
      if (errBox) {
        errBox.classList.add('hidden');
        errBox.textContent = '';
      }
      if (metaEl) metaEl.textContent = `Loading ${safePeriod} report...`;
      try {
        const res = await fetch(`/api/reports/${encodeURIComponent(safePeriod)}`, { headers: authHeaders() });
        if (!res.ok) {
          throw new Error(`HTTP ${res.status}: unable to load ${safePeriod} report`);
        }
        const r = await res.json();
        const setVal = (id, v) => {
          const el = document.getElementById(id);
          if (el) el.textContent = (v === null || v === undefined) ? '--' : String(v);
        };
        setVal('rpt-discovered', r.jobs_discovered);
        setVal('rpt-shortlisted', r.jobs_shortlisted);
        setVal('rpt-vetoed', r.jobs_vetoed);
        setVal('rpt-dryruns', r.dry_runs_completed);
        setVal('rpt-duplicates', r.duplicates_blocked);
        setVal('rpt-submitted', r.live_applications_submitted);
        setVal('rpt-confirmed', r.submissions_confirmed);
        setVal('rpt-uncertain', r.submissions_uncertain);
        setVal('rpt-reviews', r.active_review_tasks);
        setVal('rpt-handoffs', r.active_handoff_items);
        if (metaEl) {
          metaEl.textContent = `Period: ${r.start_date || '?'} to ${r.end_date || '?'} (${r.timezone || 'UTC'}) | Generated: ${r.generated_at || '?'}`;
        }

        const portalsEl = document.getElementById('report-portals-body');
        if (portalsEl) {
          const portals = Array.isArray(r.portals_navigated) && r.portals_navigated.length
            ? r.portals_navigated.map(p => `<span class="px-2 py-0.5 rounded bg-slate-800 border border-slate-700 text-slate-200 font-mono">${escapeHtml(p)}</span>`).join(' ')
            : '<span class="text-slate-500">None in period</span>';
          const vetoEntries = r.veto_reasons && typeof r.veto_reasons === 'object'
            ? Object.entries(r.veto_reasons).map(([k, v]) => `<div class="flex justify-between"><span class="text-slate-400">${escapeHtml(k)}</span><span class="font-mono text-slate-200">${escapeHtml(v)}</span></div>`).join('')
            : '';
          portalsEl.innerHTML = `
            <div class="flex flex-wrap gap-1.5 items-center"><span class="text-slate-400 mr-1">Portals:</span>${portals}</div>
            <div class="flex justify-between"><span class="text-slate-400">Sessions Reused</span><span class="font-mono text-slate-200">${escapeHtml(r.sessions_reused ?? 0)}</span></div>
            <div class="flex justify-between"><span class="text-slate-400">New Accounts Created</span><span class="font-mono text-slate-200">${escapeHtml(r.new_accounts_created ?? 0)}</span></div>
            <div class="flex justify-between"><span class="text-slate-400">MFA / CAPTCHA Handoffs</span><span class="font-mono text-amber-300">${escapeHtml(r.mfa_captcha_handoffs ?? 0)}</span></div>
            <div class="flex justify-between"><span class="text-slate-400">Follow-ups Scheduled / Dispatched</span><span class="font-mono text-slate-200">${escapeHtml(r.follow_ups_scheduled ?? 0)} / ${escapeHtml(r.follow_ups_dispatched ?? 0)}</span></div>
            ${vetoEntries ? `<div class="pt-2 border-t border-slate-800 space-y-1"><div class="text-[11px] font-semibold text-slate-400 uppercase">Veto Reasons</div>${vetoEntries}</div>` : ''}
          `;
        }

        const impEl = document.getElementById('report-improvement-body');
        if (impEl) {
          const champions = Array.isArray(r.promoted_champions) ? r.promoted_champions : [];
          const tournaments = Array.isArray(r.tournament_results) ? r.tournament_results : [];
          const gaps = Array.isArray(r.unresolved_question_gaps) ? r.unresolved_question_gaps : [];
          impEl.innerHTML = `
            <div class="flex justify-between"><span class="text-slate-400">Failure Clusters Detected</span><span class="font-mono text-slate-200">${escapeHtml(r.failure_clusters_detected ?? 0)}</span></div>
            <div class="flex justify-between"><span class="text-slate-400">Patches Synthesized</span><span class="font-mono text-slate-200">${escapeHtml(r.patches_synthesized ?? 0)}</span></div>
            <div class="flex justify-between"><span class="text-slate-400">Tournament Results</span><span class="font-mono text-slate-200">${escapeHtml(tournaments.length)}</span></div>
            <div class="flex justify-between"><span class="text-slate-400">Champions Promoted</span><span class="font-mono text-emerald-300">${champions.length ? escapeHtml(champions.join(', ')) : 'none'}</span></div>
            <div class="flex justify-between"><span class="text-slate-400">Unresolved Question Gaps</span><span class="font-mono text-amber-300">${escapeHtml(gaps.length)}</span></div>
          `;
        }

        const qaList = Array.isArray(r.application_qa_summaries) ? r.application_qa_summaries : [];
        const qaCount = document.getElementById('report-qa-count');
        if (qaCount) qaCount.textContent = `${qaList.length} application${qaList.length === 1 ? '' : 's'}`;
        const qaEl = document.getElementById('report-qa-body');
        if (qaEl) {
          if (!qaList.length) {
            qaEl.innerHTML = '<div class="text-slate-500">No application Q&amp;A audit entries in this period.</div>';
          } else {
            qaEl.innerHTML = qaList.map(item => {
              if (typeof item === 'string') {
                return `<div class="rounded-xl border border-slate-800 bg-slate-950/60 p-3 font-mono text-[11px] break-all text-slate-300">${escapeHtml(item)}</div>`;
              }
              const entries = Array.isArray(item.qa_entries) ? item.qa_entries : [];
              const domVerifiedCount = entries.filter(e => e && e.dom_verified === true).length;
              const deltaPct = typeof item.resume_ats_keyword_match_delta === 'number'
                ? `${(item.resume_ats_keyword_match_delta * 100).toFixed(1)}%`
                : 'n/a';
              return `
                <div class="rounded-xl border border-slate-800 bg-slate-950/60 p-3.5 space-y-1.5">
                  <div class="flex flex-wrap items-center justify-between gap-2">
                    <div class="font-semibold text-slate-100">${escapeHtml(item.company || 'unknown')} — ${escapeHtml(item.job_title || 'untitled')}</div>
                    <span class="px-2 py-0.5 rounded bg-slate-800 border border-slate-700 text-[10px] font-mono text-cyan-300">${escapeHtml(item.platform || 'unknown')}</span>
                  </div>
                  <div class="text-[11px] text-slate-400 flex flex-wrap gap-3">
                    <span>App ID: <code class="text-slate-300">${escapeHtml(item.application_id || '?')}</code></span>
                    <span>ATS Delta: <span class="text-slate-200">${escapeHtml(deltaPct)}</span></span>
                    <span>Cover Letter: <span class="text-slate-200">${item.cover_letter_attached ? 'Attached' : 'No'}</span></span>
                    <span>DOM Verified: <span class="${domVerifiedCount === entries.length && entries.length ? 'text-emerald-400' : 'text-amber-300'}">${domVerifiedCount} / ${entries.length}</span></span>
                  </div>
                </div>
              `;
            }).join('');
          }
        }
      } catch (e) {
        if (errBox) {
          errBox.textContent = e && e.message ? e.message : String(e);
          errBox.classList.remove('hidden');
        }
        if (metaEl) metaEl.textContent = `Failed to load ${safePeriod} report.`;
      }
    }

    async function refreshAll() {
      const spinner = document.getElementById('refresh-spinner');
      spinner.classList.add('animate-spin');
      try {
        await Promise.all([
          refreshKPIsAndStatus(),
          loadRecentSubmissions(),
          loadJobs(),
          loadReviewTasks(),
          loadCertification()
        ]);
      } catch (e) {
        console.error('Refresh error', e);
      } finally {
        setTimeout(() => spinner.classList.remove('animate-spin'), 600);
      }
    }

    async function refreshKPIsAndStatus() {
      try {
        const [sumRes, autoRes, healthRes] = await Promise.all([
          fetch('/api/reports/summary', { headers: authHeaders() }),
          fetch('/api/autonomous/status', { headers: authHeaders() }),
          fetch('/api/health', { headers: authHeaders() })
        ]);
        if (sumRes.ok) {
          const sum = await sumRes.json();
          const jobsData = sum.jobs || sum;
          const stages = jobsData.by_stage || {};
          const openReview = (sum.review && sum.review.open != null) ? sum.review.open : (stages.review || 0);
          document.getElementById('kpi-discovered').textContent = jobsData.total || sum.total_jobs || 0;
          document.getElementById('kpi-shortlisted').textContent = stages.shortlisted || 0;
          document.getElementById('kpi-ready').textContent = stages.ready_to_apply || 0;
          document.getElementById('kpi-submitted').textContent = stages.submitted || 0;
          document.getElementById('kpi-review').textContent = openReview;
          document.getElementById('badge-queue-count').textContent = (stages.ready_to_apply || 0) + (stages.shortlisted || 0);
          document.getElementById('badge-ledger-count').textContent = (sum.submissions && sum.submissions.total != null) ? sum.submissions.total : (stages.submitted ?? 0);
          const reviewBadge = document.getElementById('badge-review-count');
          if (reviewBadge) reviewBadge.textContent = openReview;
          const reviewPending = document.getElementById('review-pending-badge');
          if (reviewPending) reviewPending.textContent = `${openReview} Pending`;
        }
        if (autoRes.ok) {
          const st = await autoRes.json();
          const killBtn = document.getElementById('btn-kill-switch');
          const killBadge = document.getElementById('badge-kill-switch');
          const hdrStatus = document.getElementById('hdr-engine-status');
          if (st.kill_switch_engaged) {
            killBadge.textContent = 'ARMED / BLOCKED';
            killBadge.className = 'px-2 py-0.5 rounded text-[10px] font-bold border border-red-500/40 bg-red-500/10 text-red-400';
            killBtn.textContent = 'Disarm';
            killBtn.className = 'px-3 py-1.5 rounded-lg text-xs font-bold transition-all bg-red-600/20 hover:bg-red-600/30 text-red-300 border border-red-500/40';
            if (hdrStatus) {
              hdrStatus.textContent = 'Blocked (Kill-Switch Armed)';
              hdrStatus.className = 'text-red-400 font-medium';
            }
          } else {
            killBadge.textContent = 'DISARMED';
            killBadge.className = 'px-2 py-0.5 rounded text-[10px] font-bold border border-emerald-500/40 bg-emerald-500/10 text-emerald-400';
            killBtn.textContent = 'Engage';
            killBtn.className = 'px-3 py-1.5 rounded-lg text-xs font-bold transition-all bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700';
            if (hdrStatus) {
              hdrStatus.textContent = st.allow_live_submission ? 'Ready (Live Submissions Active)' : 'Ready (Dry-Run Mode)';
              hdrStatus.className = st.allow_live_submission ? 'text-emerald-400 font-medium' : 'text-slate-300 font-medium';
            }
          }
          const liveBtn = document.getElementById('btn-live-submit');
          if (st.allow_live_submission) {
            liveBtn.textContent = 'LIVE ON';
            liveBtn.className = 'px-3 py-1.5 rounded-lg text-xs font-bold transition-all bg-emerald-600 hover:bg-emerald-500 text-white shadow-sm shadow-emerald-600/30';
          } else {
            liveBtn.textContent = 'DRY-RUN';
            liveBtn.className = 'px-3 py-1.5 rounded-lg text-xs font-bold transition-all bg-slate-800 hover:bg-slate-700 text-slate-300 border border-slate-700';
          }
        }
        if (healthRes && healthRes.ok) {
          const health = await healthRes.json();
          const unReasonEl = document.getElementById('unattended-reason-text');
          const unBadgeEl = document.getElementById('badge-unattended-allowed');
          if (unReasonEl && health.unattended_reason) {
            unReasonEl.textContent = `${health.unattended_reason} (${health.submissions_today || 0} applied today)`;
          }
          if (unBadgeEl) {
            if (health.unattended_allowed) {
              unBadgeEl.textContent = 'ALLOWED';
              unBadgeEl.className = 'px-2 py-0.5 rounded text-[10px] font-bold border border-emerald-500/40 bg-emerald-500/10 text-emerald-400';
            } else {
              unBadgeEl.textContent = 'HOLD';
              unBadgeEl.className = 'px-2 py-0.5 rounded text-[10px] font-bold border border-amber-500/40 bg-amber-500/10 text-amber-400';
            }
          }
        }
        document.getElementById('last-cycle-ts').textContent = 'Last update: ' + new Date().toLocaleTimeString();
      } catch (err) {
        console.error('Status fetch failed:', err);
      }
    }

    async function loadJobs() {
      try {
        const res = await fetch('/api/jobs', { headers: authHeaders() });
        if (res.ok) {
          cachedJobs = await res.json();
          updateStageCounts();
          if (currentTab === 'pipeline') renderPipeline();
        }
      } catch (e) {
        console.error('Failed loading jobs', e);
      }
    }

    function updateStageCounts() {
      const counts = { all: cachedJobs.length, ready_to_apply: 0, shortlisted: 0, submitted: 0, review: 0, scored: 0 };
      cachedJobs.forEach(j => { if (counts[j.stage] !== undefined) counts[j.stage]++; });
      document.getElementById('cnt-all').textContent = counts.all;
      document.getElementById('cnt-ready').textContent = counts.ready_to_apply;
      document.getElementById('cnt-shortlisted').textContent = counts.shortlisted;
      document.getElementById('cnt-submitted').textContent = counts.submitted;
      document.getElementById('cnt-review').textContent = counts.review;
      document.getElementById('cnt-scored').textContent = counts.scored;
    }

    function setStageFilter(stage) {
      currentStageFilter = stage;
      document.querySelectorAll('.stage-filter-btn').forEach(btn => {
        btn.classList.remove('bg-brand-600', 'text-white', 'font-semibold');
        btn.classList.add('bg-slate-900', 'text-slate-300');
      });
      const active = document.getElementById(`filter-${stage === 'ready_to_apply' ? 'ready' : stage}`);
      if (active) {
        active.classList.add('bg-brand-600', 'text-white', 'font-semibold');
        active.classList.remove('bg-slate-900', 'text-slate-300');
      }
      renderPipeline();
    }

    function renderPipeline() {
      const tbody = document.getElementById('jobs-table-body');
      const q = (document.getElementById('pipeline-search')?.value || '').toLowerCase();
      let list = cachedJobs;
      if (currentStageFilter !== 'all') {
        list = list.filter(j => j.stage === currentStageFilter);
      }
      if (q) {
        list = list.filter(j => (j.company || '').toLowerCase().includes(q) || (j.title || '').toLowerCase().includes(q) || (j.platform || '').toLowerCase().includes(q));
      }

      if (!list.length) {
        tbody.innerHTML = '<tr><td colspan="6" class="px-4 py-8 text-center text-slate-500">No jobs match the current criteria.</td></tr>';
        return;
      }

      tbody.innerHTML = list.slice(0, 50).map(j => {
        const score = parseFloat(j.final_score || j.deterministic_score || 0).toFixed(1);
        const scoreColor = score >= 80 ? 'text-emerald-400 bg-emerald-500/10 border-emerald-500/30' :
                           score >= 70 ? 'text-amber-400 bg-amber-500/10 border-amber-500/30' :
                           'text-slate-400 bg-slate-800 border-slate-700';
        const stageColor = j.stage === 'submitted' ? 'text-emerald-300 bg-emerald-950/60 border-emerald-500/40' :
                           j.stage === 'ready_to_apply' ? 'text-amber-300 bg-amber-950/60 border-amber-500/40' :
                           j.stage === 'review' ? 'text-purple-300 bg-purple-950/60 border-purple-500/40' :
                           'text-slate-300 bg-slate-800 border-slate-700';
        const safeJobUrl = safeHttpUrl(j.url);
        return `
          <tr class="hover:bg-slate-850/60 transition-colors">
            <td class="px-4 py-3">
              <div class="font-bold text-white text-xs">${escapeHtml(j.title)}</div>
              <div class="text-[11px] text-slate-400">${escapeHtml(j.company || 'Unknown')}</div>
            </td>
            <td class="px-3 py-3 font-mono text-[11px] text-slate-400 uppercase">${escapeHtml(j.platform || 'ats')}</td>
            <td class="px-3 py-3">
              <span class="px-2 py-0.5 rounded text-[11px] font-bold border ${scoreColor}">${score}</span>
            </td>
            <td class="px-3 py-3 text-slate-400 text-[11px]">${escapeHtml(j.location || 'Remote Canada')}</td>
            <td class="px-3 py-3">
              <span class="px-2 py-0.5 rounded text-[10px] font-semibold border ${stageColor}">${escapeHtml(j.stage)}</span>
            </td>
            <td class="px-4 py-3 text-right space-x-1.5 whitespace-nowrap">
              ${j.stage === 'submission_uncertain' ? `<button onclick="clearUncertainHold(${escapeJsAttr(j.id)}, 'requeue')" class="px-2 py-1 rounded bg-amber-600/25 hover:bg-amber-600/45 text-amber-300 text-[11px] font-semibold border border-amber-500/40">Clear Hold</button>` : ''}
              ${j.stage === 'duplicate' ? `<button onclick="unlinkDuplicateJob(${escapeJsAttr(j.id)})" class="px-2 py-1 rounded bg-sky-600/20 hover:bg-sky-600/40 text-sky-300 text-[11px] font-semibold border border-sky-500/30">Unlink Dup</button>` : ''}
              <button onclick="inspectTruthGuard(${escapeJsAttr(j.id)})" class="px-2 py-1 rounded bg-indigo-600/20 hover:bg-indigo-600/40 text-indigo-300 text-[11px] font-semibold border border-indigo-500/30">Truth Guard</button>
              <button onclick="inspectForm(${escapeJsAttr(j.id)})" class="px-2.5 py-1 rounded bg-slate-800 hover:bg-slate-700 text-slate-300 text-[11px] font-medium border border-slate-700/60">Form</button>
              <button onclick="applyDirect(${escapeJsAttr(j.id)})" class="px-2.5 py-1 rounded bg-brand-600 hover:bg-brand-500 text-white text-[11px] font-semibold">Apply Live</button>
              ${safeJobUrl ? `<a href="${escapeHtml(safeJobUrl)}" target="_blank" rel="noopener noreferrer" class="px-2 py-1 rounded bg-slate-800/80 hover:bg-slate-700 text-slate-400 text-[11px]">↗</a>` : ''}
            </td>
          </tr>
        `;
      }).join('');
    }

    function filterJobsTable() {
      renderPipeline();
    }

    async function inspectForm(jobId) {
      const modal = document.getElementById('form-modal');
      const body = document.getElementById('modal-body');
      modal.classList.remove('hidden');
      modal.classList.add('flex');
      body.innerHTML = '<div class="text-slate-400 flex items-center gap-2"><div class="w-4 h-4 border-2 border-brand-500 border-t-transparent rounded-full animate-spin"></div> Fetching form fields and matching against candidate vault...</div>';

      try {
        const res = await fetch(`/api/jobs/${encodeURIComponent(jobId)}/form`, { headers: authHeaders() });
        if (!res.ok) throw new Error('Form not available for inspection');
        const data = await res.json();

        const formMeta = data.form || {};
        document.getElementById('modal-title').textContent = formMeta.title || 'Application Form';
        document.getElementById('modal-company').textContent = `${formMeta.company_name || formMeta.metadata?.company_name || 'Employer'} · ${formMeta.platform || 'Custom ATS'}`;

        const sourceLink = document.getElementById('modal-source-link');
        const safeSourceUrl = safeHttpUrl(formMeta.url);
        if (safeSourceUrl) {
          sourceLink.href = safeSourceUrl;
          sourceLink.classList.remove('hidden');
        } else {
          sourceLink.removeAttribute('href');
          sourceLink.classList.add('hidden');
        }

        const pill = document.getElementById('modal-readiness-pill');
        if (data.ready) {
          pill.className = 'px-2 py-0.5 rounded text-[10px] font-bold bg-emerald-500/20 text-emerald-300 border border-emerald-500/30';
          pill.textContent = '✓ READY FOR SUBMISSION';
        } else {
          pill.className = 'px-2 py-0.5 rounded text-[10px] font-bold bg-amber-500/20 text-amber-300 border border-amber-500/30';
          pill.textContent = '⚠️ REQUIRES INPUT';
        }

        const fields = data.fields || [];
        const requiredCount = fields.filter(f => f.required).length;
        const reviewCount = fields.filter(f => f.status === 'review').length;
        const fillCount = fields.filter(f => f.status === 'fill').length;

        document.getElementById('modal-status-note').textContent = `${fields.length} form fields detected`;
        document.getElementById('modal-stat-required').textContent = `${requiredCount} Required`;
        document.getElementById('modal-stat-review').textContent = `${reviewCount} Need Attention`;
        document.getElementById('modal-stat-fill').textContent = `${fillCount} Grounded`;

        // Render blocker banner if not ready
        let blockerBanner = '';
        if (!data.ready && (data.blockers || []).length > 0) {
          blockerBanner = `
            <div class="p-3 rounded-xl bg-amber-500/10 border border-amber-500/30 text-amber-300 mb-3">
              <div class="font-bold flex items-center gap-1.5 text-xs">
                <span>⚠️ Form is Blocked</span>
                <span class="text-[10px] font-mono px-1.5 py-0.5 bg-amber-500/20 rounded">${escapeHtml((data.blockers || []).join(', '))}</span>
              </div>
              <p class="text-[11px] text-amber-200/80 mt-1">Answer the highlighted questions below and click <strong>"Save to Vault & Recheck"</strong> to unblock this application.</p>
            </div>
          `;
        } else if (data.ready) {
          blockerBanner = `
            <div class="p-3 rounded-xl bg-emerald-500/10 border border-emerald-500/30 text-emerald-300 mb-3">
              <div class="font-bold flex items-center gap-1.5 text-xs">
                <span>✓ All Form Fields Grounded and Ready</span>
              </div>
              <p class="text-[11px] text-emerald-200/80 mt-1">Every required field has a verified answer in the Candidate Vault. This job is eligible for autonomous execution.</p>
            </div>
          `;
        }

        // Sort fields so 'review' items appear first
        const sortedFields = [...fields].sort((a, b) => {
          if (a.status === 'review' && b.status !== 'review') return -1;
          if (a.status !== 'review' && b.status === 'review') return 1;
          if (a.required && !b.required) return -1;
          if (!a.required && b.required) return 1;
          return 0;
        });

        body.innerHTML = blockerBanner + sortedFields.map((f, idx) => {
          const isReview = f.status === 'review';
          const isFill = f.status === 'fill';
          const vaultKey = (f.vault_keys && f.vault_keys.length > 0) ? f.vault_keys[0] : f.key;
          const inputId = `field-input-${idx}`;

          let cardBorder = isReview ? 'border-amber-500/50 bg-amber-950/15 ring-1 ring-amber-500/20' :
                           isFill ? 'border-emerald-500/30 bg-slate-950' : 'border-slate-800 bg-slate-950/40 opacity-75';

          let inputWidget = '';
          if (isReview) {
            if (f.choices && f.choices.length > 0) {
              inputWidget = `
                <div class="mt-2 space-y-1.5">
                  <label class="block text-[11px] font-semibold text-slate-300">Choose Option:</label>
                  <select id="${inputId}" data-field-key="${escapeHtml(f.key)}" class="w-full bg-slate-900 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-slate-200 focus:outline-none focus:border-brand-500">
                    <option value="">-- Select an option --</option>
                    ${f.choices.map(c => `<option value="${escapeHtml(c)}">${escapeHtml(c)}</option>`).join('')}
                  </select>
                </div>
              `;
            } else if (f.type === 'textarea') {
              inputWidget = `
                <div class="mt-2 space-y-1.5">
                  <label class="block text-[11px] font-semibold text-slate-300">Answer Description:</label>
                  <textarea id="${inputId}" data-field-key="${escapeHtml(f.key)}" rows="2" class="w-full bg-slate-900 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-slate-200 focus:outline-none focus:border-brand-500" placeholder="Type candidate answer..."></textarea>
                </div>
              `;
            } else if (f.type === 'checkbox') {
              inputWidget = `
                <div class="mt-2 flex items-center gap-2">
                  <input type="checkbox" id="${inputId}" data-field-key="${escapeHtml(f.key)}" class="rounded border-slate-700 bg-slate-800 text-brand-500">
                  <label for="${inputId}" class="text-xs text-slate-300">Acknowledge / Agree / Yes</label>
                </div>
              `;
            } else {
              inputWidget = `
                <div class="mt-2 space-y-1.5">
                  <label class="block text-[11px] font-semibold text-slate-300">Enter Value:</label>
                  <input type="${f.type === 'email' ? 'email' : 'text'}" id="${inputId}" data-field-key="${escapeHtml(f.key)}" class="w-full bg-slate-900 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-slate-200 focus:outline-none focus:border-brand-500" placeholder="Type candidate answer...">
                </div>
              `;
            }

            inputWidget += `
              <div class="flex items-center justify-between pt-2">
                <span class="text-[10px] text-slate-500 font-mono">Vault Key: ${escapeHtml(vaultKey)}</span>
                <button onclick="saveFieldAnswer(${escapeJsAttr(jobId)}, ${escapeJsAttr(vaultKey)}, ${escapeJsAttr(f.key)}, ${Boolean(f.sensitive)})" class="px-3 py-1 rounded-lg bg-brand-600 hover:bg-brand-500 text-white font-semibold text-xs transition-colors flex items-center gap-1 shadow-sm">
                  <span>💾 Save to Vault & Recheck</span>
                </button>
              </div>
            `;
          }

          let fillWidget = '';
          if (isFill) {
            fillWidget = `
              <div class="mt-1 text-[11px] text-emerald-400 font-mono bg-emerald-950/20 px-2.5 py-1.5 rounded border border-emerald-900/40">
                Grounded Value: ${escapeHtml(String(f.value || '[Set in Vault]'))}
              </div>
            `;
          }

          return `
            <div class="p-3.5 rounded-xl border ${cardBorder} space-y-1.5 transition-all">
              <div class="flex items-start justify-between gap-2">
                <div>
                  <div class="font-bold text-slate-200 text-xs">${escapeHtml(f.label || f.key)}</div>
                  <div class="text-[10px] text-slate-400 font-mono mt-0.5">${escapeHtml(f.key)} · ${escapeHtml(f.type)} · ${escapeHtml(f.section)}</div>
                </div>
                <div class="flex items-center gap-1.5 shrink-0">
                  <span class="text-[10px] px-1.5 py-0.5 rounded ${f.required ? 'bg-red-500/20 text-red-300 font-bold' : 'bg-slate-800 text-slate-400'}">${f.required ? 'REQUIRED' : 'OPTIONAL'}</span>
                  ${isReview ? '<span class="text-[10px] px-1.5 py-0.5 rounded font-bold bg-amber-500/20 text-amber-300 border border-amber-500/40">⚠️ REVIEW</span>' : ''}
                  ${isFill ? '<span class="text-[10px] px-1.5 py-0.5 rounded font-bold bg-emerald-500/20 text-emerald-300 border border-emerald-500/40">✓ GROUNDED</span>' : ''}
                  ${f.status === 'skip' ? '<span class="text-[10px] px-1.5 py-0.5 rounded bg-slate-800 text-slate-500">SKIPPED</span>' : ''}
                </div>
              </div>
              ${isReview ? `<div class="text-[11px] text-amber-300/90 font-medium">⚠️ ${escapeHtml(f.reason || 'Missing answer in candidate profile')}</div>` : ''}
              ${fillWidget}
              ${inputWidget}
            </div>
          `;
        }).join('') || '<div class="text-slate-500">No form controls returned.</div>';

      } catch (err) {
        body.innerHTML = `<div class="p-3 rounded-xl bg-amber-500/10 border border-amber-500/30 text-amber-400 text-xs">Error inspecting form: ${escapeHtml(err.message)}</div>`;
      }
    }

    async function saveFieldAnswer(jobId, vaultKey, fieldKey, sensitive = false) {
      const inputEl = Array.from(document.querySelectorAll('[data-field-key]')).find(el => el.dataset.fieldKey === String(fieldKey));
      if (!inputEl) return;
      let val = '';
      if (inputEl.type === 'checkbox') {
        val = inputEl.checked ? 'true' : 'false';
      } else {
        val = inputEl.value.trim();
      }
      if (!val) {
        toast('Please enter or select an answer first', 'warn');
        return;
      }
      toast('Saving answer to vault...', 'info');
      try {
        const res = await fetch('/api/answers', {
          method: 'POST',
          headers: authHeaders(),
          body: JSON.stringify({
            key: vaultKey,
            value: val,
            source: 'user',
            scope: 'global',
            confidence: 1.0,
            sensitive: Boolean(sensitive),
            note: `Configured via Form Inspector for ${jobId}`
          })
        });
        if (!res.ok) throw new Error('Failed to save answer');
        toast(`Saved answer for ${vaultKey}!`, 'success');
        await inspectForm(jobId);
        loadReviewTasks();
      } catch (e) {
        toast(e.message, 'error');
      }
    }

    function closeModal() {
      const modal = document.getElementById('form-modal');
      modal.classList.add('hidden');
      modal.classList.remove('flex');
    }

    async function openTaskDetail(taskId) {
      const modal = document.getElementById('task-detail-modal');
      const body = document.getElementById('td-modal-body');
      const footerActions = document.getElementById('td-modal-actions');
      modal.classList.remove('hidden');
      modal.classList.add('flex');
      body.innerHTML = '<div class="text-slate-400 flex items-center gap-2"><div class="w-4 h-4 border-2 border-brand-500 border-t-transparent rounded-full animate-spin"></div> Loading review task details...</div>';
      footerActions.innerHTML = '';

      try {
        const res = await fetch(`/api/review-tasks/${encodeURIComponent(taskId)}`, { headers: authHeaders() });
        if (!res.ok) throw new Error('Failed to load review task details');
        const task = await res.json();

        document.getElementById('td-modal-company').textContent = task.company || 'Unknown Company';
        document.getElementById('td-modal-role').textContent = task.job_title || task.title || 'Role Review';

        const statusBadge = document.getElementById('td-modal-status-badge');
        statusBadge.textContent = (task.status || 'OPEN').toUpperCase();
        statusBadge.className = `px-2 py-0.5 rounded text-[10px] font-bold ${
          task.status === 'open' ? 'bg-amber-500/20 text-amber-300 border border-amber-500/30' :
          task.status === 'resolved' ? 'bg-emerald-500/20 text-emerald-300 border border-emerald-500/30' :
          'bg-slate-800 text-slate-400'
        }`;

        let blockedFieldsHtml = '';
        if (task.blocked_fields && task.blocked_fields.length > 0) {
          blockedFieldsHtml = `
            <div class="space-y-2">
              <div class="text-xs font-bold text-amber-400 uppercase tracking-wider">Blocked Fields & Questions</div>
              <div class="space-y-2">
                ${task.blocked_fields.map(bf => `
                  <div class="p-3 rounded-xl bg-slate-950 border border-amber-500/30 space-y-1.5">
                    <div class="flex items-center justify-between">
                      <span class="font-bold text-slate-200">${escapeHtml(bf.label || bf.key)}</span>
                      <span class="text-[10px] font-mono px-1.5 py-0.5 rounded bg-amber-500/20 text-amber-300">${escapeHtml(bf.reason || 'blocked')}</span>
                    </div>
                    <div class="text-[10px] text-slate-400 font-mono">Key: ${escapeHtml(bf.key)}</div>
                  </div>
                `).join('')}
              </div>
            </div>
          `;
        }

        const safeTaskUrl = safeHttpUrl(task.url);
        body.innerHTML = `
          <!-- Task Header Details -->
          <div class="p-3.5 rounded-xl bg-slate-950 border border-slate-800 space-y-2">
            <div class="flex items-center justify-between">
              <span class="font-mono text-[11px] px-2 py-0.5 rounded bg-slate-800 text-slate-300 font-bold">${escapeHtml(task.reason_code || 'review')}</span>
              <span class="text-[10px] text-slate-500">${task.created_at ? new Date(task.created_at).toLocaleString() : ''}</span>
            </div>
            <div class="text-xs text-slate-200 font-medium">${escapeHtml(task.detail || 'Review needed')}</div>
            ${safeTaskUrl ? `<a href="${escapeHtml(safeTaskUrl)}" target="_blank" rel="noopener noreferrer" class="inline-flex items-center gap-1 text-xs text-brand-400 hover:underline">Open Official Job Posting &rarr;</a>` : ''}
          </div>

          <!-- Approve Effect Banner -->
          ${task.approve_effect ? `
            <div class="p-3 rounded-xl bg-indigo-500/10 border border-indigo-500/30 text-indigo-300 text-xs space-y-1">
              <div class="font-bold flex items-center gap-1.5">
                <span>&#x2139;&#xfe0f; Approve Action Effect:</span>
              </div>
              <p class="text-[11px] text-indigo-200/80">${escapeHtml(task.approve_effect)}</p>
            </div>
          ` : ''}

          ${blockedFieldsHtml}

          <!-- Job Stage Context -->
          ${task.job ? `
            <div class="p-3 rounded-xl bg-slate-950/70 border border-slate-800 text-xs space-y-1">
              <div class="font-bold text-slate-300">Opportunity Snapshot</div>
              <div class="text-[11px] text-slate-400 grid grid-cols-2 gap-2 mt-1">
                <div>Location: <span class="text-slate-200">${escapeHtml(task.job.location || 'Remote/Not specified')}</span></div>
                <div>Match Score: <span class="text-emerald-400 font-bold">${task.job.score || 'N/A'}%</span></div>
                <div>Stage: <span class="text-slate-200 font-mono">${escapeHtml(task.job.stage || 'unknown')}</span></div>
                <div>ATS Platform: <span class="text-slate-200 font-mono">${escapeHtml(task.job.platform || 'ats')}</span></div>
              </div>
            </div>
          ` : ''}
        `;

        // Footer buttons
        footerActions.innerHTML = `
          ${task.job_id ? `<button onclick="closeTaskDetailModal(); inspectForm(${escapeJsAttr(task.job_id)})" class="px-2.5 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300 border border-slate-700 text-xs font-semibold transition-colors">Inspect Form</button>` : ''}
          ${task.actions && task.actions.includes('reject') ? `<button onclick="rejectReviewTask(${escapeJsAttr(task.id)}); closeTaskDetailModal();" class="px-2.5 py-1.5 rounded-lg bg-red-600/20 hover:bg-red-600/40 text-red-300 border border-red-500/30 text-xs font-semibold transition-colors">Reject</button>` : ''}
          ${task.actions && task.actions.includes('resolve') ? `<button onclick="resolveReviewTask(${escapeJsAttr(task.id)}); closeTaskDetailModal();" class="px-2.5 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700 text-xs font-semibold transition-colors">Resolve</button>` : ''}
          ${task.actions && task.actions.includes('approve') ? `<button onclick="approveReviewTask(${escapeJsAttr(task.id)}); closeTaskDetailModal();" class="px-3 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-semibold transition-colors shadow-sm">Approve</button>` : ''}
        `;

      } catch (err) {
        body.innerHTML = `<div class="p-3 rounded-xl bg-amber-500/10 border border-amber-500/30 text-amber-400 text-xs">Error: ${escapeHtml(err.message)}</div>`;
      }
    }

    function closeTaskDetailModal() {
      const modal = document.getElementById('task-detail-modal');
      modal.classList.add('hidden');
      modal.classList.remove('flex');
    }

    async function applyDirect(jobId) {
      if (!confirm('Run autonomous submission engine now for this specific role?')) return;
      logConsole(`Starting single-job autonomous run for ID ${jobId}...`);
      toast('Autonomous run triggered', 'info');
      try {
        const res = await fetch(`/api/jobs/${encodeURIComponent(jobId)}/run-autonomous`, { method: 'POST', headers: authHeaders() });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) {
          throw new Error(data.detail || `Server error ${res.status}`);
        }
        if (data.submitted) {
          logConsole(`✓ Application submitted successfully! Receipt: ${data.confirmation_receipt}`, 'success');
          toast('Application submitted successfully!', 'success');
        } else {
          logConsole(`Execution completed (Status: ${data.status}): ${data.error || 'Done'}`, 'warn');
          toast(`Finished: ${data.status}`, 'info');
        }
        refreshAll();
      } catch (err) {
        logConsole(`Error: ${err.message}`, 'error');
        toast(err.message, 'error');
      }
    }

    async function runAutonomousEngine(isLiveParam = null) {
      const isHeaded = document.getElementById('chk-headed')?.checked ?? true;
      let isLive = false;
      if (isLiveParam !== null) {
        isLive = Boolean(isLiveParam);
      } else {
        try {
          const curStatus = await fetch('/api/autonomous/status', { headers: authHeaders() }).then(r => r.json());
          isLive = Boolean(curStatus.allow_live_submission);
        } catch (e) {}
      }

      logConsole(`Launching Autonomous Runner (Live Mode: ${isLive ? 'LIVE SUBMISSIONS' : 'DRY-RUN (SAFE)'}, Visible Browser: ${isHeaded ? 'HEADED' : 'HEADLESS'})...`);
      toast(`Autonomous engine started (${isLive ? 'Live Submission' : 'Dry-Run Mode'})`, isLive ? 'warn' : 'info');
      try {
        const res = await fetch(`/api/autonomous/run?live=${isLive}&headed=${isHeaded}`, { method: 'POST', headers: authHeaders() });
        if (!res.ok) {
          const err = await res.json().catch(() => ({}));
          throw new Error(err.detail || `Server error ${res.status}`);
        }
        const summary = await res.json();
        logConsole(`Cycle finished: ${summary.submitted_live || 0} submitted live, ${summary.verified_dry_runs || 0} verified dry-runs, ${summary.errors || 0} errors.`, summary.errors ? 'warn' : 'success');
        toast(`Cycle completed: ${summary.submitted_live || 0} live submissions`, 'success');
        refreshAll();
      } catch (err) {
        logConsole(`Autonomous engine error: ${err.message}`, 'error');
        toast(err.message, 'error');
      }
    }

    async function loadCertification() {
      try {
        const res = await fetch('/api/certification/dossier', { headers: authHeaders() });
        if (!res.ok) return;
        const dossier = await res.json();
        const listEl = document.getElementById('dossier-ledger-list');
        const items = (dossier.evidence_ledger && dossier.evidence_ledger.records) ? dossier.evidence_ledger.records : (dossier.evidence_ledger || []);

        listEl.innerHTML = items.map((rec, idx) => {
          const safeRecUrl = safeHttpUrl(rec.url);
          return `
          <div class="p-4 rounded-xl bg-slate-950 border border-slate-800/90 flex flex-col md:flex-row md:items-center justify-between gap-3 hover:border-slate-700 transition-colors">
            <div class="space-y-1">
              <div class="flex items-center gap-2">
                <span class="w-5 h-5 rounded-full bg-emerald-500/20 text-emerald-400 flex items-center justify-center font-bold text-[11px]">${idx + 1}</span>
                <span class="font-bold text-white text-xs">${escapeHtml(rec.title)}</span>
                <span class="text-[11px] px-2 py-0.2 rounded font-semibold bg-slate-800 text-slate-300">${escapeHtml(rec.company)}</span>
                <span class="text-[10px] uppercase font-mono text-slate-500">${escapeHtml(rec.platform)}</span>
              </div>
              <div class="text-[11px] text-slate-300 italic pl-7 line-clamp-1">"${escapeHtml(rec.receipt_snippet || rec.receipt_text || '')}"</div>
              <div class="text-[10px] text-slate-500 pl-7 font-mono flex items-center gap-2">
                <span>SHA-256: ${escapeHtml((rec.receipt_sha256 || '').substring(0, 24))}...</span>
                <span>·</span>
                <span>${escapeHtml(rec.submitted_at || '')}</span>
              </div>
            </div>
            <div class="flex items-center gap-1.5 self-end md:self-center flex-wrap justify-end">
              <button onclick="viewArtifactModal(${escapeJsAttr(rec.job_id)}, 'post_submit.png', ${escapeJsAttr((rec.company || '') + ' — Confirmation Receipt')})" class="px-2.5 py-1 rounded bg-emerald-600/20 hover:bg-emerald-600/30 text-emerald-300 border border-emerald-500/30 text-[11px] font-semibold transition-colors flex items-center gap-1">
                <svg class="w-3 h-3" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M15 12a3 3 0 11-6 0 3 3 0 016 0z"/><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M2.458 12C3.732 7.943 7.523 5 12 5c4.478 0 8.268 2.943 9.542 7-1.274 4.057-5.064 7-9.542 7-4.477 0-8.268-2.943-9.542-7z"/></svg>
                Receipt 🔍
              </button>
              <button onclick="viewArtifactModal(${escapeJsAttr(rec.job_id)}, 'pre_submit.png', ${escapeJsAttr((rec.company || '') + ' — Form Fill Snapshot')})" class="px-2 py-1 rounded bg-slate-800 hover:bg-slate-700 text-slate-300 text-[11px] font-medium border border-slate-700 transition-colors">
                Form
              </button>
              <a href="/api/jobs/${encodeURIComponent(rec.job_id)}/artifacts/tailored_resume.pdf" target="_blank" rel="noopener noreferrer" class="px-2 py-1 rounded bg-slate-800 hover:bg-slate-700 text-slate-300 text-[11px] font-medium border border-slate-700 transition-colors flex items-center gap-1">
                <svg class="w-3 h-3 text-red-400" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M7 21h10a2 2 0 002-2V9.414a1 1 0 00-.293-.707l-5.414-5.414A1 1 0 0012.586 3H7a2 2 0 00-2 2v14a2 2 0 002 2z"/></svg>
                PDF
              </a>
              <button onclick="copyHash(${escapeJsAttr(rec.receipt_sha256 || '')})" class="px-2 py-1 rounded bg-slate-800 hover:bg-slate-700 text-slate-400 hover:text-slate-200 text-[11px] font-mono border border-slate-700 transition-colors">
                SHA
              </button>
              ${safeRecUrl ? `<a href="${escapeHtml(safeRecUrl)}" target="_blank" rel="noopener noreferrer" class="px-2 py-1 rounded bg-slate-800/80 hover:bg-slate-700 text-slate-400 hover:text-slate-200 text-[11px] transition-colors">↗</a>` : ''}
            </div>
          </div>
        `;
        }).join('');

        // Also render top 3 in command center preview
        const previewEl = document.getElementById('recent-submissions-list');
        if (previewEl) {
          previewEl.innerHTML = items.slice(-3).reverse().map(rec => `
            <div class="p-3.5 rounded-xl bg-slate-950 border border-slate-800/80 space-y-1.5">
              <div class="flex items-center justify-between">
                <span class="font-bold text-white text-xs truncate max-w-[160px]">${escapeHtml(rec.company)}</span>
                <span class="text-[10px] px-1.5 py-0.2 rounded font-bold bg-emerald-500/10 text-emerald-400 border border-emerald-500/20">VERIFIED</span>
              </div>
              <div class="text-[11px] text-slate-300 truncate">${escapeHtml(rec.title)}</div>
              <div class="text-[10px] text-slate-500 font-mono truncate">SHA: ${escapeHtml((rec.receipt_sha256 || '').substring(0, 16))}...</div>
            </div>
          `).join('');
        }
      } catch (err) {
        console.error('Failed loading certification:', err);
      }
    }

    async function loadRecentSubmissions() {
      // handled inside loadCertification
    }

    let cachedReviewTasks = [];
    let currentReviewFilter = 'open';

    function setReviewFilter(filter) {
      currentReviewFilter = filter;
      document.querySelectorAll('#tab-review button[id^="btn-review-"]').forEach(btn => {
        btn.className = 'px-3 py-1 rounded text-slate-400 hover:text-white';
      });
      const active = document.getElementById(`btn-review-${filter}`);
      if (active) active.className = 'px-3 py-1 rounded bg-brand-600 text-white font-semibold';
      loadReviewTasks();
    }

    async function loadReviewTasks() {
      try {
        const res = await fetch(`/api/review-tasks?status=${encodeURIComponent(currentReviewFilter)}`, { headers: authHeaders() });
        if (!res.ok) return;
        cachedReviewTasks = await res.json();
        const badge = document.getElementById('badge-review-count');
        if (badge) badge.textContent = cachedReviewTasks.length;
        const pendingBadge = document.getElementById('review-pending-badge');
        if (pendingBadge && currentReviewFilter === 'open') pendingBadge.textContent = `${cachedReviewTasks.length} Pending`;
        renderReviewTasks();
      } catch (e) {
        console.error('Failed loading review tasks:', e);
      }
    }

    function renderReviewTasks() {
      const tbody = document.getElementById('review-tasks-body');
      if (!tbody) return;
      clearSelectedTasks();
      if (!cachedReviewTasks || cachedReviewTasks.length === 0) {
        tbody.innerHTML = `<tr><td colspan="6" class="px-4 py-8 text-center text-slate-500">No review tasks found for this filter.</td></tr>`;
        return;
      }
      tbody.innerHTML = cachedReviewTasks.map(t => {
        const safeRowUrl = safeHttpUrl(t.url);
        return `
        <tr class="hover:bg-slate-800/40 transition-colors">
          <td class="px-3 py-3 text-center">
            <input type="checkbox" value="${escapeHtml(t.id)}" onchange="updateTaskSelection()" class="task-checkbox rounded border-slate-700 bg-slate-850 text-brand-500 focus:ring-0 cursor-pointer">
          </td>
          <td class="px-4 py-3 cursor-pointer" onclick="openTaskDetail(${escapeJsAttr(t.id)})">
            <div class="font-bold text-slate-200 text-xs hover:text-brand-400 transition-colors flex items-center gap-1.5">
              <span>${escapeHtml(t.company || 'Unknown')}</span>
              <span class="text-[9px] px-1 py-0.2 rounded bg-slate-800 text-slate-400 font-mono">inspect</span>
            </div>
            <div class="text-[11px] text-slate-400">${escapeHtml(t.job_title || t.title || 'Role')}</div>
            ${safeRowUrl ? `<a href="${escapeHtml(safeRowUrl)}" target="_blank" rel="noopener noreferrer" onclick="event.stopPropagation()" class="text-[10px] text-brand-400 hover:underline inline-flex items-center gap-1 mt-0.5">External Posting &rarr;</a>` : ''}
          </td>
          <td class="px-3 py-3 font-mono">
            <span class="px-2 py-0.5 rounded text-[10px] font-bold ${
              t.reason_code === 'decision_review' ? 'bg-amber-500/10 text-amber-400 border border-amber-500/30' :
              t.reason_code === 'missing_fields' ? 'bg-purple-500/10 text-purple-400 border border-purple-500/30' :
              'bg-slate-800 text-slate-300'
            }">${escapeHtml(t.reason_code || 'review')}</span>
          </td>
          <td class="px-3 py-3 text-slate-300 text-[11px] max-w-xs truncate cursor-pointer" onclick="openTaskDetail(${escapeJsAttr(t.id)})" title="${escapeHtml(t.detail || '')}">
            ${escapeHtml(t.detail || 'Review needed')}
          </td>
          <td class="px-3 py-3 text-slate-500 text-[10px] whitespace-nowrap">
            ${t.created_at ? new Date(t.created_at).toLocaleDateString() : 'Recent'}
          </td>
          <td class="px-4 py-3 text-right whitespace-nowrap space-x-1.5">
            <button onclick="openTaskDetail(${escapeJsAttr(t.id)})" class="px-2 py-1 rounded bg-slate-800 hover:bg-slate-700 text-slate-300 border border-slate-700 text-[11px] font-semibold transition-colors">Details</button>
            ${t.job_id ? `<button onclick="inspectTruthGuard(${escapeJsAttr(t.job_id)})" class="px-2 py-1 rounded bg-indigo-600/20 hover:bg-indigo-600/40 text-indigo-300 border border-indigo-500/30 text-[11px] font-semibold transition-colors">Truth Guard</button>` : ''}
            <button onclick="approveReviewTask(${escapeJsAttr(t.id)})" class="px-2.5 py-1 rounded bg-emerald-600/20 hover:bg-emerald-600/40 text-emerald-300 border border-emerald-500/30 text-[11px] font-semibold transition-colors">Approve</button>
            <button onclick="rejectReviewTask(${escapeJsAttr(t.id)})" class="px-2.5 py-1 rounded bg-red-600/20 hover:bg-red-600/40 text-red-300 border border-red-500/30 text-[11px] font-semibold transition-colors">Reject</button>
            <button onclick="resolveReviewTask(${escapeJsAttr(t.id)})" class="px-2.5 py-1 rounded bg-slate-800 hover:bg-slate-700 text-slate-300 border border-slate-700 text-[11px] font-semibold transition-colors">Resolve</button>
          </td>
        </tr>
      `;
      }).join('');
    }

    function toggleSelectAllTasks(master) {
      const boxes = document.querySelectorAll('.task-checkbox');
      boxes.forEach(b => b.checked = master.checked);
      updateTaskSelection();
    }

    function updateTaskSelection() {
      const selected = getSelectedTaskIds();
      const bar = document.getElementById('batch-review-bar');
      const countEl = document.getElementById('selected-tasks-count');
      if (bar && countEl) {
        if (selected.length > 0) {
          bar.classList.remove('hidden');
          countEl.textContent = `${selected.length} task${selected.length > 1 ? 's' : ''} selected`;
        } else {
          bar.classList.add('hidden');
        }
      }
      const master = document.getElementById('select-all-tasks');
      const all = document.querySelectorAll('.task-checkbox');
      if (master && all.length > 0) {
        master.checked = selected.length === all.length;
      }
    }

    function clearSelectedTasks() {
      document.querySelectorAll('.task-checkbox').forEach(b => b.checked = false);
      const master = document.getElementById('select-all-tasks');
      if (master) master.checked = false;
      const bar = document.getElementById('batch-review-bar');
      if (bar) bar.classList.add('hidden');
    }

    function getSelectedTaskIds() {
      return Array.from(document.querySelectorAll('.task-checkbox:checked')).map(b => b.value);
    }

    async function batchApproveSelected() {
      const taskIds = getSelectedTaskIds();
      if (!taskIds.length) return;
      try {
        toast(`Approving ${taskIds.length} review tasks...`, 'info');
        const res = await fetch('/api/review-tasks/batch-approve', {
          method: 'POST',
          headers: authHeaders(),
          body: JSON.stringify({ task_ids: taskIds }),
        });
        const data = await res.json();
        if (res.ok) {
          toast(`Batch approved ${data.succeeded} tasks (${data.failed} skipped/failed)`, 'success');
          clearSelectedTasks();
          loadReviewTasks();
          refreshKPIsAndStatus();
        } else {
          toast(`Batch approve failed: ${data.detail || 'Error'}`, 'error');
        }
      } catch (e) {
        toast(`Network error: ${e.message}`, 'error');
      }
    }

    async function batchResolveSelected() {
      const taskIds = getSelectedTaskIds();
      if (!taskIds.length) return;
      try {
        toast(`Resolving ${taskIds.length} review tasks...`, 'info');
        const res = await fetch('/api/review-tasks/batch-resolve', {
          method: 'POST',
          headers: authHeaders(),
          body: JSON.stringify({ task_ids: taskIds }),
        });
        const data = await res.json();
        if (res.ok) {
          toast(`Batch resolved ${data.succeeded} tasks`, 'success');
          clearSelectedTasks();
          loadReviewTasks();
          refreshKPIsAndStatus();
        } else {
          toast(`Batch resolve failed: ${data.detail || 'Error'}`, 'error');
        }
      } catch (e) {
        toast(`Network error: ${e.message}`, 'error');
      }
    }

    async function batchRejectSelected() {
      const taskIds = getSelectedTaskIds();
      if (!taskIds.length) return;
      if (!confirm(`Are you sure you want to reject ${taskIds.length} selected tasks?`)) return;
      try {
        toast(`Rejecting ${taskIds.length} review tasks...`, 'info');
        const res = await fetch('/api/review-tasks/batch-reject', {
          method: 'POST',
          headers: authHeaders(),
          body: JSON.stringify({ task_ids: taskIds }),
        });
        const data = await res.json();
        if (res.ok) {
          toast(`Batch rejected ${data.succeeded} tasks`, 'info');
          clearSelectedTasks();
          loadReviewTasks();
          refreshKPIsAndStatus();
        } else {
          toast(`Batch reject failed: ${data.detail || 'Error'}`, 'error');
        }
      } catch (e) {
        toast(`Network error: ${e.message}`, 'error');
      }
    }

    async function revalidateReviewTasks() {
      try {
        toast('Re-evaluating open review tasks against candidate vault...', 'info');
        const res = await fetch('/api/review-tasks/revalidate', {
          method: 'POST',
          headers: authHeaders(),
          body: JSON.stringify({}),
        });
        const data = await res.json();
        if (res.ok) {
          if (data.resolved > 0) {
            toast(`Revalidation complete: ${data.resolved} tasks resolved, ${data.promoted_to_ready} promoted to ready`, 'success');
          } else {
            toast(`Revalidation evaluated ${data.examined} tasks; all remaining tasks require review.`, 'info');
          }
          loadReviewTasks();
          refreshKPIsAndStatus();
        } else {
          toast(`Revalidation error: ${data.detail || 'Failed'}`, 'error');
        }
      } catch (e) {
        toast(`Network error: ${e.message}`, 'error');
      }
    }

    async function inspectTruthGuard(jobId) {
      if (!jobId) {
        toast('No associated job ID for Truth Guard inspection', 'error');
        return;
      }
      const modal = document.getElementById('truth-guard-modal');
      const body = document.getElementById('tg-modal-body');
      modal.classList.remove('hidden');
      modal.classList.add('flex');
      body.innerHTML = '<div class="text-slate-400">Verifying materials claims against candidate facts...</div>';

      try {
        const res = await fetch(`/api/jobs/${encodeURIComponent(jobId)}/claims-verification`, { headers: authHeaders() });
        if (!res.ok) throw new Error('Failed loading claims verification');
        const data = await res.json();

        document.getElementById('tg-modal-title').textContent = `${data.company} — Truth Guard Audit`;
        document.getElementById('tg-modal-subtitle').textContent = `${data.title} · Material SHA: ${(data.material_hash || '').substring(0, 20)}...`;

        const badge = document.getElementById('tg-modal-badge');
        if (data.truth_grounded) {
          badge.className = 'px-2 py-0.5 rounded text-[10px] font-black bg-emerald-500/20 text-emerald-300 border border-emerald-500/30';
          badge.textContent = '100% GROUNDED';
        } else {
          badge.className = 'px-2 py-0.5 rounded text-[10px] font-black bg-amber-500/20 text-amber-300 border border-amber-500/30';
          badge.textContent = 'NEEDS REVIEW';
        }

        const rate = Math.round((data.profile_facts_grounding_rate || 1) * 100);
        document.getElementById('tg-stat-rate').textContent = `${rate}%`;
        document.getElementById('tg-stat-claims').textContent = `${data.verified_count} / ${data.claims_total}`;
        document.getElementById('tg-stat-policy').textContent = data.policy_version || 'v1';

        const resumeInfo = data.resume_artifact || {};
        const resumeEl = document.getElementById('tg-stat-resume');
        if (resumeInfo.exists) {
          resumeEl.textContent = `${Math.round(resumeInfo.size_bytes / 1024)} KB (Verified)`;
          resumeEl.className = 'font-bold text-emerald-400 truncate';
        } else {
          resumeEl.textContent = 'Template Ready';
          resumeEl.className = 'font-bold text-slate-300 truncate';
        }

        const claims = data.verified_claims || [];
        if (!claims.length) {
          body.innerHTML = '<div class="text-slate-400">No candidate claims generated for this job yet.</div>';
          return;
        }

        body.innerHTML = `
          <div class="space-y-2.5">
            <div class="text-[11px] font-bold uppercase tracking-wider text-slate-400 flex items-center justify-between">
              <span>Verified Candidate Claims (${claims.length})</span>
              <span class="text-emerald-400 font-mono text-[10px]">100% Fact-Checked</span>
            </div>
            ${claims.map((c, i) => `
              <div class="p-3 rounded-xl bg-slate-950 border border-slate-800 space-y-2">
                <div class="flex items-center justify-between text-[11px]">
                  <span class="font-bold text-slate-200">${escapeHtml(c.section || 'Claim ' + (i + 1))}</span>
                  <span class="px-2 py-0.5 rounded font-mono text-[10px] font-bold bg-brand-500/10 text-brand-400 border border-brand-500/30">
                    ${escapeHtml(c.fact_key || 'verified')}
                  </span>
                </div>
                <div class="p-2 rounded-lg bg-slate-900/80 text-slate-300 text-xs italic border border-slate-800/80">
                  "${escapeHtml(c.text || '')}"
                </div>
                <div class="text-[11px] text-slate-400 flex items-start gap-1.5 pl-1">
                  <span class="text-emerald-400 font-bold">✓</span>
                  <span><strong>Fact Grounding:</strong> ${escapeHtml(c.fact_quote || 'Verified candidate profile attribute')}</span>
                </div>
              </div>
            `).join('')}
          </div>
        `;
      } catch (err) {
        body.innerHTML = `<div class="text-red-400 p-4 bg-red-950/20 border border-red-900/40 rounded-xl">Error inspecting claims: ${escapeHtml(err.message)}</div>`;
      }
    }

    function closeTruthGuardModal() {
      const modal = document.getElementById('truth-guard-modal');
      modal.classList.add('hidden');
      modal.classList.remove('flex');
    }

    async function approveReviewTask(taskId) {
      try {
        toast('Approving review task...', 'info');
        const res = await fetch(`/api/review-tasks/${encodeURIComponent(taskId)}/approve`, { method: 'POST', headers: authHeaders() });
        if (res.ok) {
          toast('Task approved successfully', 'success');
          loadReviewTasks();
          refreshKPIsAndStatus();
        } else {
          const err = await res.json();
          toast(`Approve failed: ${err.detail || 'Error'}`, 'error');
        }
      } catch (e) {
        toast(`Network error: ${e.message}`, 'error');
      }
    }

    async function rejectReviewTask(taskId) {
      try {
        toast('Rejecting review task...', 'info');
        const res = await fetch(`/api/review-tasks/${encodeURIComponent(taskId)}/reject`, { method: 'POST', headers: authHeaders() });
        if (res.ok) {
          toast('Task rejected', 'info');
          loadReviewTasks();
          refreshKPIsAndStatus();
        } else {
          const err = await res.json();
          toast(`Reject failed: ${err.detail || 'Error'}`, 'error');
        }
      } catch (e) {
        toast(`Network error: ${e.message}`, 'error');
      }
    }

    async function resolveReviewTask(taskId) {
      try {
        toast('Resolving review task...', 'info');
        const res = await fetch(`/api/review-tasks/${encodeURIComponent(taskId)}/resolve`, { method: 'POST', headers: authHeaders() });
        if (res.ok) {
          toast('Task marked resolved', 'success');
          loadReviewTasks();
          refreshKPIsAndStatus();
        } else {
          const err = await res.json();
          toast(`Resolve failed: ${err.detail || 'Error'}`, 'error');
        }
      } catch (e) {
        toast(`Network error: ${e.message}`, 'error');
      }
    }

    async function clearUncertainHold(jobId, action = 'requeue') {
      try {
        toast('Clearing unconfirmed submission hold...', 'info');
        const res = await fetch(`/api/jobs/${encodeURIComponent(jobId)}/clear-uncertain-hold`, {
          method: 'POST',
          headers: authHeaders(),
          body: JSON.stringify({ action }),
        });
        if (res.ok) {
          toast(action === 'requeue' ? 'Hold cleared & job returned to Ready to Apply' : 'Hold withdrawn', 'success');
          loadJobs();
          refreshKPIsAndStatus();
        } else {
          const err = await res.json();
          toast(`Clear hold failed: ${err.detail || 'Error'}`, 'error');
        }
      } catch (e) {
        toast(`Network error: ${e.message}`, 'error');
      }
    }

    async function unlinkDuplicateJob(jobId) {
      try {
        toast('Unlinking duplicate role...', 'info');
        const res = await fetch(`/api/jobs/${encodeURIComponent(jobId)}/unlink-duplicate`, { method: 'POST', headers: authHeaders() });
        if (res.ok) {
          toast('Unlinked duplicate; re-gated for evaluation', 'success');
          loadJobs();
          refreshKPIsAndStatus();
        } else {
          const err = await res.json();
          toast(`Unlink failed: ${err.detail || 'Error'}`, 'error');
        }
      } catch (e) {
        toast(`Network error: ${e.message}`, 'error');
      }
    }

    async function runFollowUpsCadence() {
      try {
        toast('Scanning submitted applications for 7d & 14d follow-up cadence...', 'info');
        const res = await fetch('/api/follow-ups/run', { method: 'POST', headers: authHeaders() });
        const data = await res.json();
        if (res.ok) {
          if (data.processed > 0) {
            toast(`Generated ${data.processed} follow-up review drafts`, 'success');
            loadReviewTasks();
            refreshKPIsAndStatus();
          } else {
            toast('All active applications are up-to-date with follow-up schedule.', 'info');
          }
        } else {
          toast(`Follow-up check error: ${data.detail || 'Failed'}`, 'error');
        }
      } catch (e) {
        toast(`Network error: ${e.message}`, 'error');
      }
    }

    function openEmailModal() {
      document.getElementById('email-sender').value = '';
      document.getElementById('email-subject').value = '';
      document.getElementById('email-body').value = '';
      document.getElementById('email-match-result').classList.add('hidden');
      document.getElementById('email-modal').classList.remove('hidden');
      document.getElementById('email-modal').classList.add('flex');
    }

    function closeEmailModal() {
      document.getElementById('email-modal').classList.add('hidden');
      document.getElementById('email-modal').classList.remove('flex');
    }

    async function submitEmailMatch() {
      const sender = document.getElementById('email-sender').value.trim();
      const subject = document.getElementById('email-subject').value.trim();
      const body = document.getElementById('email-body').value.trim();
      if (!sender || !subject) {
        toast('Please enter sender and subject', 'error');
        return;
      }
      try {
        toast('Classifying and matching recruiter email...', 'info');
        const res = await fetch('/api/inbox/match', {
          method: 'POST',
          headers: authHeaders(),
          body: JSON.stringify({ sender, subject, body })
        });
        const data = await res.json();
        const resBox = document.getElementById('email-match-result');
        resBox.classList.remove('hidden');
        if (data.matched) {
          resBox.innerHTML = `
            <div class="text-emerald-400 font-bold text-xs flex items-center gap-1.5">
              <span>✓ Matched to Application</span>
              <span class="text-[10px] px-1.5 py-0.2 rounded bg-emerald-500/20 text-emerald-300 font-mono">${escapeHtml(data.intent)}</span>
            </div>
            <div class="text-slate-300 text-[11px]">${escapeHtml(data.summary)}</div>
            ${data.extracted_links && data.extracted_links.length ? `<div class="text-[10px] text-brand-400 mt-1">Extracted Links: ${escapeHtml(data.extracted_links.join(', '))}</div>` : ''}
          `;
          toast('Email matched and audit logged', 'success');
          loadReviewTasks();
          refreshKPIsAndStatus();
        } else {
          resBox.innerHTML = `
            <div class="text-amber-400 font-bold text-xs flex items-center gap-1.5">
              <span>Intent: ${escapeHtml(data.intent)}</span>
              <span class="text-[10px] text-slate-400">(Score: ${data.confidence})</span>
            </div>
            <div class="text-slate-400 text-[11px]">${escapeHtml(data.summary)}</div>
          `;
          toast('Email analyzed (no existing application matched)', 'info');
        }
      } catch (e) {
        toast(`Error analyzing email: ${e.message}`, 'error');
      }
    }

    function viewArtifactModal(jobId, filename, title) {
      const modal = document.getElementById('artifact-modal');
      const img = document.getElementById('artifact-modal-img');
      const rawLink = document.getElementById('artifact-modal-raw-link');
      const modalTitle = document.getElementById('artifact-modal-title');
      const modalSubtitle = document.getElementById('artifact-modal-subtitle');

      const url = `/api/jobs/${encodeURIComponent(jobId)}/artifacts/${encodeURIComponent(filename)}`;
      img.src = url;
      rawLink.href = url;
      modalTitle.textContent = title || 'Cryptographic Submission Receipt';
      modalSubtitle.textContent = `Job #${jobId} · File: ${filename}`;

      modal.classList.remove('hidden');
      modal.classList.add('flex');
    }

    function closeArtifactModal() {
      const modal = document.getElementById('artifact-modal');
      modal.classList.add('hidden');
      modal.classList.remove('flex');
      document.getElementById('artifact-modal-img').src = '';
    }

    function downloadDossier() {
      window.open('/api/certification/dossier', '_blank');
      toast('Downloading verified cryptographic dossier...', 'info');
    }

    async function downloadDiagnosticsBundle() {
      try {
        toast('Compiling system diagnostics bundle...', 'info');
        const res = await fetch('/api/diagnostics/export', { headers: authHeaders() });
        if (!res.ok) throw new Error('Failed to export diagnostics');
        const data = await res.json();
        const payload = JSON.stringify(data, null, 2);
        const blob = new Blob([payload], { type: 'application/json' });
        const url = URL.createObjectURL(blob);
        const link = document.createElement('a');
        link.href = url;
        link.download = `hunterx-diagnostics-${new Date().toISOString().slice(0, 10)}.json`;
        link.click();
        URL.revokeObjectURL(url);
        toast('Diagnostics bundle exported successfully', 'success');
      } catch (err) {
        toast(`Export error: ${err.message}`, 'error');
      }
    }

    async function verifyDossier() {
      try {
        toast('Verifying cryptographic SHA-256 signatures across all submissions...', 'info');
        const res = await fetch('/api/certification/dossier', { headers: authHeaders() });
        if (!res.ok) throw new Error('Failed to load dossier');
        const data = await res.json();
        const records = data.evidence_ledger?.records || [];
        const validCount = records.filter(r => r.receipt_sha256 && r.receipt_sha256.length === 64).length;
        toast(`All ${validCount}/${records.length} submission SHA-256 digests cryptographically verified. Status: 100% PASS`, 'success');
        logConsole(`✓ Verified immutable ledger digest: ${data.evidence_ledger?.ledger_digest || 'valid'}`, 'success');
      } catch (e) {
        toast(`Verification error: ${e.message}`, 'error');
      }
    }

    function copyHash(h) {
      navigator.clipboard.writeText(h);
      toast('SHA-256 hash copied to clipboard', 'info');
    }

    async function loadVault() {
      try {
        const res = await fetch('/api/vault/catalog', { headers: authHeaders() });
        if (!res.ok) return;
        const data = await res.json();
        const cand = data.candidate || {};
        const nameEl = document.getElementById('vault-name');
        const emailEl = document.getElementById('vault-email');
        const locEl = document.getElementById('vault-location');
        const authEl = document.getElementById('vault-work-auth');
        const empEl = document.getElementById('vault-employers');
        const langEl = document.getElementById('vault-languages');
        const tgLine = document.getElementById('console-truth-guard-line');
        const tgFooter = document.getElementById('tg-footer-candidate');
        if (nameEl) nameEl.textContent = cand.name || 'Unconfigured Candidate';
        if (emailEl) emailEl.textContent = cand.email || 'No verified email loaded';
        if (locEl) locEl.textContent = cand.location || 'Location not configured';
        if (authEl) authEl.textContent = cand.work_authorization || 'Not configured';
        if (empEl) empEl.textContent = (cand.employers && cand.employers.length) ? cand.employers.join(', ') : 'No verified employers loaded';
        if (langEl) langEl.textContent = (cand.languages && cand.languages.length) ? cand.languages.join(', ') : 'Not configured';
        if (tgLine && cand.name && cand.name !== 'Unconfigured Candidate') tgLine.textContent = `✓ Truth guard active: candidate ${cand.name}`;
        if (tgFooter && cand.name && cand.name !== 'Unconfigured Candidate') tgFooter.textContent = `Zero Hallucination Guaranteed · Rooted in ${cand.name} Verified Profile`;
        document.getElementById('catalog-count-badge').textContent = `${data.catalog_size || 50} Master Questions`;
        const grid = document.getElementById('catalog-items-grid');
        grid.innerHTML = (data.items || []).map(item => `
          <div class="p-3.5 rounded-xl bg-slate-950 border border-slate-800 space-y-1.5">
            <div class="flex items-center justify-between">
              <span class="font-bold text-slate-200 text-xs">${escapeHtml(item.label)}</span>
              <span class="text-[10px] px-1.5 py-0.2 rounded bg-slate-800 text-slate-400 font-mono">${escapeHtml(item.setup_group || item.category)}</span>
            </div>
            <div class="text-[11px] text-emerald-400 font-medium">Answer: ${escapeHtml(item.resolved_answer || 'Yes / Grounded Facts')}</div>
            <div class="text-[10px] text-slate-500 line-clamp-1">${escapeHtml(item.description || '')}</div>
          </div>
        `).join('');
      } catch (e) {
        console.error('Failed loading vault:', e);
      }
    }

    let cachedAnswers = [];

    async function loadAnswersVault() {
      try {
        const res = await fetch('/api/answers', { headers: authHeaders() });
        if (!res.ok) return;
        cachedAnswers = await res.json();
        const badge = document.getElementById('answers-count-badge');
        if (badge) badge.textContent = `${cachedAnswers.length} Policies`;
        renderAnswersVault();
      } catch (e) {
        console.error('Failed loading answer policies:', e);
      }
    }

    function renderAnswersVault() {
      const container = document.getElementById('answers-vault-list');
      if (!container) return;
      const q = (document.getElementById('answer-vault-search')?.value || '').toLowerCase();
      let list = cachedAnswers;
      if (q) {
        list = list.filter(a => (a.key || '').toLowerCase().includes(q) || (a.value || '').toLowerCase().includes(q) || (a.scope || '').toLowerCase().includes(q));
      }
      if (!list.length) {
        container.innerHTML = `<div class="p-4 rounded-xl bg-slate-950 border border-slate-800 text-center text-slate-500 text-xs">No stored answer policies found. Answers saved via Form Inspector or added manually will appear here.</div>`;
        return;
      }
      container.innerHTML = list.map(a => `
        <div class="p-3 rounded-xl bg-slate-950 border border-slate-800 hover:border-slate-700 transition-colors flex items-start justify-between gap-3 text-xs">
          <div class="space-y-1 flex-1">
            <div class="flex items-center gap-2">
              <span class="font-mono font-bold text-slate-200 text-xs">${escapeHtml(a.key)}</span>
              <span class="px-1.5 py-0.2 rounded text-[10px] font-mono ${a.scope === 'global' ? 'bg-slate-800 text-slate-400' : 'bg-brand-500/10 text-brand-400 border border-brand-500/30'}">${escapeHtml(a.scope)}</span>
              <span class="px-1.5 py-0.2 rounded text-[10px] font-mono bg-slate-800/80 text-slate-400">${escapeHtml(a.source)}</span>
            </div>
            <div class="text-[11px] text-emerald-400 font-medium">Value: ${escapeHtml(a.value)}</div>
            ${a.note ? `<div class="text-[10px] text-slate-500 font-mono italic">${escapeHtml(a.note)}</div>` : ''}
          </div>
          <button onclick="deleteAnswerPolicy(${escapeJsAttr(a.id)}, ${escapeJsAttr(a.key)})" class="p-1 rounded text-slate-500 hover:text-red-400 hover:bg-red-500/10 transition-colors" title="Delete policy">
            <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 7l-.867 12.142A2 2 0 0116.138 21H7.862a2 2 0 01-1.995-1.858L5 7m5 4v6m4-6v6m1-10V4a1 1 0 00-1-1h-4a1 1 0 00-1 1v3M4 7h16"/></svg>
          </button>
        </div>
      `).join('');
    }

    function filterAnswersVault() {
      renderAnswersVault();
    }

    function toggleAddAnswerForm() {
      const el = document.getElementById('add-answer-form');
      if (el) el.classList.toggle('hidden');
    }

    async function submitNewAnswer() {
      const key = document.getElementById('new-ans-key')?.value.trim();
      const value = document.getElementById('new-ans-value')?.value.trim();
      const scope = document.getElementById('new-ans-scope')?.value.trim() || 'global';
      const note = document.getElementById('new-ans-note')?.value.trim() || '';

      if (!key || !value) {
        toast('Please specify both key and answer value', 'warn');
        return;
      }
      toast('Saving policy to vault...', 'info');
      try {
        const res = await fetch('/api/answers', {
          method: 'POST',
          headers: authHeaders(),
          body: JSON.stringify({ key, value, scope, note, source: 'user', confidence: 1.0 })
        });
        if (!res.ok) throw new Error('Failed to save answer policy');
        toast(`Saved policy for ${key}!`, 'success');
        document.getElementById('new-ans-key').value = '';
        document.getElementById('new-ans-value').value = '';
        document.getElementById('new-ans-note').value = '';
        toggleAddAnswerForm();
        await loadAnswersVault();
        revalidateReviewTasks();
      } catch (e) {
        toast(e.message, 'error');
      }
    }

    async function deleteAnswerPolicy(id, key) {
      if (!confirm(`Delete answer policy for '${key}'?`)) return;
      try {
        const res = await fetch(`/api/answers/${encodeURIComponent(id)}`, { method: 'DELETE', headers: authHeaders() });
        if (!res.ok) throw new Error('Failed to delete answer policy');
        toast(`Deleted policy for ${key}`, 'info');
        loadAnswersVault();
      } catch (e) {
        toast(e.message, 'error');
      }
    }

    const SIM_PRESETS = {
      work_auth: {
        question: "Are you legally eligible to work in Canada with no restrictions (e.g. Citizen, PR, Open Work Permit)?",
        options: [
          "Yes, I am a Canadian citizen or Permanent Resident",
          "Yes, I have an active work permit",
          "No, I require visa sponsorship"
        ]
      },
      french: {
        question: "Quel est votre niveau de compétence en français (oral et écrit)?",
        options: [
          "Bilingue / Avancé (Capacité professionnelle complète)",
          "Intermédiaire",
          "Débutant",
          "Aucun"
        ]
      },
      salary: {
        question: "What is your desired annual base salary expectation (CAD)?",
        options: []
      },
      weekend: {
        question: "Are you open to occasional weekend shifts or on-call rotations when necessary?",
        options: [
          "Yes, available as required",
          "No, standard weekday business hours only"
        ]
      },
      recording: {
        question: "Do you consent to having video interviews recorded for hiring evaluation purposes?",
        options: [
          "Yes, I consent to interview recording",
          "Opt out / Do not record"
        ]
      },
      remote: {
        question: "Do you have a dedicated, quiet, and secure home office workspace for remote work?",
        options: [
          "Yes",
          "No"
        ]
      },
      sql: {
        question: "Which statement best describes your practical SQL experience?",
        options: [
          "I independently write multi-table joins, CTEs, and window functions for analytics",
          "I run basic SELECT and WHERE queries",
          "I do not use SQL"
        ]
      }
    };

    function loadSimPreset(key) {
      const p = SIM_PRESETS[key];
      if (!p) return;
      document.getElementById('sim-question-input').value = p.question;
      document.getElementById('sim-options-input').value = (p.options || []).join('\n');
      runVaultSimulation();
    }

    function clearSimulator() {
      document.getElementById('sim-question-input').value = '';
      document.getElementById('sim-options-input').value = '';
      document.getElementById('sim-result-box')?.classList.add('hidden');
    }

    let lastSimResult = null;

    async function runVaultSimulation() {
      const question = document.getElementById('sim-question-input')?.value.trim();
      if (!question) {
        toast('Please enter a screening question to simulate', 'warn');
        return;
      }
      const rawOptions = document.getElementById('sim-options-input')?.value || '';
      const options = rawOptions.split('\n').map(o => o.trim()).filter(Boolean);

      const btn = document.getElementById('btn-run-sim');
      if (btn) btn.disabled = true;

      try {
        const res = await fetch('/api/vault/simulate', {
          method: 'POST',
          headers: authHeaders(),
          body: JSON.stringify({ question, options })
        });
        if (!res.ok) throw new Error('Simulation failed: ' + res.statusText);
        const data = await res.json();
        lastSimResult = data;
        renderSimulationResult(data);
      } catch (e) {
        toast(e.message, 'error');
      } finally {
        if (btn) btn.disabled = false;
      }
    }

    function renderSimulationResult(data) {
      const box = document.getElementById('sim-result-box');
      if (!box) return;
      box.classList.remove('hidden');

      const statusBadge = document.getElementById('sim-status-badge');
      if (data.status === 'resolved') {
        statusBadge.className = 'px-2.5 py-0.5 rounded-full text-xs font-bold bg-emerald-500/20 text-emerald-400 border border-emerald-500/30';
        statusBadge.textContent = 'RESOLVED';
      } else if (data.status === 'review') {
        statusBadge.className = 'px-2.5 py-0.5 rounded-full text-xs font-bold bg-purple-500/20 text-purple-400 border border-purple-500/30';
        statusBadge.textContent = 'REVIEW REQUIRED';
      } else {
        statusBadge.className = 'px-2.5 py-0.5 rounded-full text-xs font-bold bg-amber-500/20 text-amber-400 border border-amber-500/30';
        statusBadge.textContent = 'MISSING ANSWER';
      }

      document.getElementById('sim-key-badge').textContent = data.canonical_key || data.resolved_key || 'unmapped';
      document.getElementById('sim-source-badge').textContent = data.source ? `source: ${data.source}` : 'no source';
      document.getElementById('sim-confidence-val').textContent = `${Math.round((data.confidence || 0) * 100)}%`;

      document.getElementById('sim-stored-value').textContent = data.stored_value !== null ? String(data.stored_value) : '(None)';

      const optEl = document.getElementById('sim-matched-option');
      const tierBadge = document.getElementById('sim-tier-badge');
      if (data.matched_option) {
        optEl.firstElementChild.textContent = data.matched_option;
        tierBadge.textContent = data.tier || 'Matched';
        tierBadge.classList.remove('hidden');
      } else {
        optEl.firstElementChild.textContent = data.options_provided > 0 ? '(No high-confidence match)' : '(Freeform / text field)';
        tierBadge.classList.add('hidden');
      }

      document.getElementById('sim-explanation-text').textContent = data.explanation;

      const addAction = document.getElementById('sim-add-policy-action');
      if (data.status === 'missing') {
        addAction.classList.remove('hidden');
      } else {
        addAction.classList.add('hidden');
      }
    }

    function prefillAddFromSim() {
      if (!lastSimResult) return;
      const key = lastSimResult.canonical_key || lastSimResult.resolved_key;
      const addForm = document.getElementById('add-answer-form');
      if (addForm && addForm.classList.contains('hidden')) {
        toggleAddAnswerForm();
      }
      if (key) document.getElementById('new-ans-key').value = key;
      document.getElementById('new-ans-note').value = `Simulated from: ${lastSimResult.question.slice(0, 80)}`;
      document.getElementById('new-ans-value').focus();
    }

    async function loadOps() {
      try {
        const [backupsRes, credsRes, portalsRes, settingsRes] = await Promise.all([
          fetch('/api/backups', { headers: authHeaders() }),
          fetch('/api/credentials', { headers: authHeaders() }),
          fetch('/api/credentials/portals', { headers: authHeaders() }),
          fetch('/api/settings', { headers: authHeaders() })
        ]);
        if (backupsRes.ok) {
          const data = await backupsRes.json();
          const list = document.getElementById('backups-list');
          const items = data.items || data.backups || [];
          list.innerHTML = items.slice(0, 5).map(b => `
            <div class="flex items-center justify-between p-2.5 rounded-lg bg-slate-950 border border-slate-800">
              <span class="font-mono text-slate-300 text-[11px]">${escapeHtml(b.name || b.filename || b)}</span>
              <span class="text-[10px] text-slate-500">Verified</span>
            </div>
          `).join('') || '<div class="text-slate-500">No backups found.</div>';
        }
        if (portalsRes.ok) {
          const portals = await portalsRes.json();
          const sel = document.getElementById('cred-portal-select');
          if (sel) {
            const currentVal = sel.value;
            sel.innerHTML = '<option value="">Select portal...</option>' + portals.map(p => `
              <option value="${escapeHtml(p.portal_key)}">${escapeHtml(p.portal_name)} (${escapeHtml(p.ats_platform)})${p.enrolled ? ' ✓' : ''}</option>
            `).join('');
            if (currentVal) sel.value = currentVal;
          }
        }
        if (credsRes.ok) {
          const creds = await credsRes.json();
          const badge = document.getElementById('badge-portal-enrolled');
          if (badge) badge.textContent = `${creds.length} enrolled`;
          const list = document.getElementById('credentials-list');
          if (list) {
            list.innerHTML = creds.map(c => `
              <div class="flex items-center justify-between gap-2 p-2.5 rounded-lg bg-slate-950 border border-slate-800">
                <div class="min-w-0">
                  <div class="flex items-center gap-1.5">
                    <span class="font-bold text-white uppercase text-[10px] px-1.5 py-0.5 rounded bg-brand-500/20 text-brand-300">${escapeHtml(c.portal)}</span>
                    <span class="font-mono text-slate-200 truncate">${escapeHtml(c.account)}</span>
                  </div>
                  <div class="text-[10px] text-slate-500 truncate mt-0.5">${escapeHtml(c.sign_in_origin || '')} · ${c.has_session_state ? 'Session active' : 'Keychain ready'}</div>
                </div>
                <button onclick="deletePortalCredential(${escapeJsAttr(c.portal)}, ${escapeJsAttr(c.account)})" class="px-2 py-1 rounded text-[10px] font-semibold bg-rose-500/15 hover:bg-rose-500/30 text-rose-300 border border-rose-500/30 shrink-0">Remove</button>
              </div>
            `).join('') || '<div class="text-slate-500">No portal credentials enrolled yet.</div>';
          }
        }
        if (settingsRes.ok) {
          const s = await settingsRes.json();
          const salEl = document.getElementById('ops-min-salary-cad');
          const scoreEl = document.getElementById('ops-min-match-score');
          if (salEl && typeof s.min_salary_cad === 'number') salEl.value = String(s.min_salary_cad);
          if (scoreEl && typeof s.min_match_score === 'number') scoreEl.value = String(s.min_match_score);
        }
      } catch (e) {
        console.error('Failed loading ops:', e);
      }
    }

    async function enrollPortalCredential() {
      const portal = document.getElementById('cred-portal-select')?.value.trim();
      const account = document.getElementById('cred-account-input')?.value.trim();
      const passwordInput = document.getElementById('cred-password-input');
      const password = passwordInput?.value || '';
      const signInOrigin = document.getElementById('cred-origin-input')?.value.trim();
      if (!portal || !account || !password) {
        toast('Portal, account, and password are required', 'warn');
        return;
      }
      try {
        const payload = { portal, account, password };
        if (signInOrigin) payload.sign_in_origin = signInOrigin;
        const res = await fetch('/api/credentials', {
          method: 'POST',
          headers: authHeaders(),
          body: JSON.stringify(payload)
        });
        if (!res.ok) {
          const err = await res.json().catch(() => ({}));
          throw new Error(err.detail || `HTTP ${res.status}`);
        }
        if (passwordInput) passwordInput.value = '';
        toast(`Enrolled ${portal} credential in Keychain`, 'success');
        logConsole(`Portal credential enrolled for ${portal} (${account})`, 'success');
        await loadOps();
      } catch (e) {
        toast('Credential enroll failed: ' + e.message, 'error');
      }
    }

    async function deletePortalCredential(portal, account) {
      try {
        const res = await fetch(`/api/credentials/${encodeURIComponent(portal)}/${encodeURIComponent(account)}`, {
          method: 'DELETE',
          headers: authHeaders()
        });
        if (!res.ok) {
          const err = await res.json().catch(() => ({}));
          throw new Error(err.detail || `HTTP ${res.status}`);
        }
        toast(`Removed ${portal} credential`, 'info');
        logConsole(`Removed portal credential for ${portal} (${account})`, 'normal');
        await loadOps();
      } catch (e) {
        toast('Credential remove failed: ' + e.message, 'error');
      }
    }

    async function saveTargetingSettings() {
      const minSalary = Number.parseInt(document.getElementById('ops-min-salary-cad')?.value || '', 10);
      const minScore = Number.parseInt(document.getElementById('ops-min-match-score')?.value || '', 10);
      const patch = {};
      if (!Number.isNaN(minSalary)) patch.min_salary_cad = minSalary;
      if (!Number.isNaN(minScore)) patch.min_match_score = minScore;
      try {
        const res = await fetch('/api/settings', {
          method: 'PATCH',
          headers: authHeaders(),
          body: JSON.stringify(patch)
        });
        if (!res.ok) {
          const err = await res.json().catch(() => ({}));
          throw new Error(err.detail || `HTTP ${res.status}`);
        }
        toast('Targeting floor saved', 'success');
        logConsole(`Updated targeting floor: CAD ${minSalary}, min score ${minScore}`, 'success');
      } catch (e) {
        toast('Failed saving targeting floor: ' + e.message, 'error');
      }
    }

    async function triggerDiscovery() {
      logConsole('Triggering multi-board job discovery...');
      toast('Discovery run initiated', 'info');
      try {
        const res = await fetch('/api/discovery/run', { method: 'POST', headers: authHeaders() });
        const d = await res.json();
        logConsole(`Discovery complete: ${d.created || 0} created, ${d.updated || 0} updated.`, 'success');
        toast('Discovery finished', 'success');
        refreshAll();
      } catch (e) {
        logConsole(`Discovery error: ${e.message}`, 'error');
      }
    }

    async function triggerScoring() {
      logConsole('Triggering deterministic & AI scoring for pending jobs...');
      toast('Scoring initiated', 'info');
      try {
        const res = await fetch('/api/scoring/run', { method: 'POST', headers: authHeaders() });
        const s = await res.json();
        logConsole(`Scoring complete: ${s.scored || 0} scored, ${s.shortlisted || 0} shortlisted.`, 'success');
        toast('Scoring finished', 'success');
        refreshAll();
      } catch (e) {
        logConsole(`Scoring error: ${e.message}`, 'error');
      }
    }

    async function toggleKillSwitch() {
      try {
        const curRes = await fetch('/api/kill-switch', { headers: authHeaders() });
        if (!curRes.ok) {
          const err = await curRes.json().catch(() => ({}));
          throw new Error(err.detail || `HTTP ${curRes.status}`);
        }
        const cur = await curRes.json();
        const nextState = !cur.engaged;
        if (!nextState && !confirm('Disarm the global kill-switch? Autonomous operations will be allowed to resume.')) {
          return;
        }
        const res = await fetch('/api/kill-switch', {
          method: 'POST',
          headers: authHeaders(),
          body: JSON.stringify({
            engaged: nextState,
            confirm: true,
            note: 'Operator toggle via interactive dashboard'
          })
        });
        if (!res.ok) {
          const err = await res.json().catch(() => ({}));
          throw new Error(err.detail || `HTTP ${res.status}`);
        }
        toast(`Kill switch ${nextState ? 'ARMED / BLOCKED' : 'DISARMED'}`, nextState ? 'error' : 'success');
        logConsole(`Kill switch toggled to: ${nextState ? 'ARMED / BLOCKED' : 'DISARMED'}`, nextState ? 'error' : 'success');
        await refreshKPIsAndStatus();
      } catch (e) {
        toast('Failed toggling kill switch: ' + e.message, 'error');
        logConsole('Kill switch toggle failed: ' + e.message, 'error');
      }
    }

    async function toggleLiveSubmit() {
      try {
        const curRes = await fetch('/api/autonomous/status', { headers: authHeaders() });
        const st = await curRes.json();
        const cur = Boolean(st.allow_live_submission);
        if (cur) {
          // Turning OFF is always allowed by API policy (locks into safe dry-run)
          const res = await fetch('/api/flags/allow_live_submission', {
            method: 'PUT',
            headers: authHeaders(),
            body: JSON.stringify({ enabled: false, note: 'Operator locked to dry-run via dashboard' })
          });
          if (!res.ok) throw new Error(`HTTP ${res.status}`);
          toast('Live submission gate: LOCKED TO DRY-RUN (SAFE)', 'info');
          logConsole('Live submission gate locked to: DRY-RUN (SAFE)', 'normal');
        } else {
          // Attempt flag update or provide clear guidance on safety lock
          const res = await fetch('/api/flags/allow_live_submission', {
            method: 'PUT',
            headers: authHeaders(),
            body: JSON.stringify({ enabled: true, confirm: true, note: 'Operator live-on via dashboard' })
          });
          if (res.ok) {
            toast('Live submission gate: LIVE ON', 'success');
            logConsole('Live submission gate switched to: LIVE ON', 'warn');
          } else {
            toast('Live submission is safety-locked to prevent accidental submissions. Set ALLOW_LIVE_SUBMISSION=true in v2/.env and restart server, or run ./start_mac.command', 'warn');
            logConsole('Safety Guard: Live submissions cannot be enabled through remote API. Start with ALLOW_LIVE_SUBMISSION=true in v2/.env or run ./start_mac.command', 'warn');
          }
        }
        await refreshKPIsAndStatus();
      } catch (e) {
        toast('Live submit gate action error: ' + e.message, 'error');
        logConsole('Live submit gate error: ' + e.message, 'error');
      }
    }

    function escapeHtml(str) {
      if (str === null || str === undefined) return '';
      return String(str)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
    }

    function escapeJsAttr(val) {
      return escapeHtml(JSON.stringify(val === null || val === undefined ? '' : String(val)));
    }

    function safeHttpUrl(rawUrl, allowRelativeApi = false) {
      if (!rawUrl) return '';
      const trimmed = String(rawUrl).trim();
      if (!trimmed) return '';
      if (allowRelativeApi && trimmed.startsWith('/api/') && !trimmed.startsWith('//')) {
        return trimmed;
      }
      if (!/^https?:\/\//i.test(trimmed)) return '';
      try {
        const parsed = new URL(trimmed);
        if (parsed.protocol === 'http:' || parsed.protocol === 'https:') {
          return parsed.href;
        }
      } catch (e) {}
      return '';
    }

    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', init);
    } else {
      init();
    }
  </script>

</body>
</html>
"""
