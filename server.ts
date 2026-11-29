import express from "express";
import fs from "fs";
import { phase1Handler } from "./server/nflPhase1.ts";
import { nflRoleResearchHandler } from "./server/nflRoleResearch.ts";
import { nflIndependentHandler } from "./server/nflIndependent.ts";
import { loadCurrentNfl } from "./server/nflCurrent.ts";
import { projectionFeedHandler } from "./server/projectionFeeds.ts";
import { nhlCountResearchHandler } from "./server/nhlCountResearch.ts";
import { nbaResearchHandler } from "./server/nbaResearch.ts";
import { nbaV3ShadowHandler } from "./server/nbaV3Shadow.ts";
import { nbaSpecialistHandler } from "./server/nbaSpecialist.ts";
import { nbaIndependentShadowHandler } from "./server/nbaIndependentShadow.ts";
import { nbaPlayerResearchHandler } from "./server/nbaPlayerResearch.ts";
import { nbaRollingResearchHandler, nbaRollingGradeHandler } from "./server/nbaRollingResearch.ts";
import { nbaSystemPicksHandler } from "./server/nbaSystemPicks.ts";
import { soccerResearchHandler } from "./server/soccerResearch.ts";
import {soccerForwardStatusHandler} from "./server/soccerForwardStatus.ts";
import {soccerPlayerResearchHandler} from "./server/soccerPlayerResearch.ts";
import {soccerPlayerBoardHandler,parseSoccerPlayerCohort} from "./server/soccerPlayerBoard.ts";
import {soccerEspnPlayerBoardHandler} from "./server/soccerEspnBoard.ts";
import { upcomingFixturesHandler } from "./server/upcomingFixtures.ts";
import path from "path";
import { createServer as createViteServer } from "vite";
import {
  evaluatePitchMatchup,
  getPredictionTensor,
  FEATURED_STARTERS,
  FEATURED_BATTERS
} from "./src/utils/pitchMatchupTensor.ts";
import {
  calculateBullpenExposure,
  TEAM_BULLPENS
} from "./src/utils/bullpenExposureEngine.ts";
import {
  LineupMarkovSimulatorTS,
  DEFAULT_LINEUP_OBPS
} from "./src/utils/lineupMarkovSimulator.ts";

async function startServer() {
  const app = express();
  const PORT = 3000;

  app.use(express.json());

  // Persistent cache and in-flight request deduping to handle Render cold starts and rate limits gracefully
  const API_CACHE_PATH = path.join(process.cwd(), "data", "api-cache.json");
  interface CacheRecord {
    timestamp: number;
    data: any;
  }
  const upstreamCache = new Map<string, CacheRecord>();
  const inFlightUpstream = new Map<string, Promise<any>>();
  const rateLimitCooldowns = new Map<string, number>();

  try {
    if (fs.existsSync(API_CACHE_PATH)) {
      const diskData = JSON.parse(fs.readFileSync(API_CACHE_PATH, "utf8"));
      for (const [key, value] of Object.entries(diskData)) {
        upstreamCache.set(key, { timestamp: Date.now(), data: value });
      }
      console.log(`[Proxy Server] Seeded cache with ${upstreamCache.size} endpoints from ${API_CACHE_PATH}`);
    }
  } catch (err: any) {
    console.warn("[Proxy Server] Failed to load disk cache:", err?.message || err);
  }

  let saveCacheTimeout: NodeJS.Timeout | null = null;
  const persistCacheToDisk = () => {
    if (saveCacheTimeout) return;
    saveCacheTimeout = setTimeout(() => {
      saveCacheTimeout = null;
      try {
        const obj: Record<string, any> = {};
        for (const [k, v] of upstreamCache.entries()) {
          obj[k] = v.data;
        }
        fs.writeFileSync(API_CACHE_PATH, JSON.stringify(obj), "utf8");
      } catch (e: any) {
        console.warn("[Proxy Server] Error saving cache to disk:", e?.message || e);
      }
    }, 5000);
  };

  const getEndpointDefaultFallback = (endpoint: string): any => {
    switch (endpoint) {
      case "/predictions":
        return [];
      case "/games":
        return [];
      case "/health":
        return { status: "ok", last_updated: new Date().toISOString(), models_loaded: [] };
      case "/record":
        return {
          summary: { total: 0, hits: 0, misses: 0, hit_rate: 0 },
          by_prop: {},
          by_confidence: {},
          results: [],
          last_updated: new Date().toISOString()
        };
      case "/tennis/predictions":
        return {
          generated_at_utc: new Date().toISOString(),
          published_markets: ["moneyline"],
          picks: [],
          markets: {}
        };
      case "/cfb/predictions":
        return {
          generated_at_utc: new Date().toISOString(),
          season: 2026,
          week: 1,
          picks: [],
          markets: {}
        };
      case "/nhl/predictions":
        return {
          generated_at_utc: new Date().toISOString(),
          season: 2026,
          game_date: null,
          picks: [],
          markets: {}
        };
      default:
        return null;
    }
  };

  // Helper to fetch from upstream API with smart caching, rate-limit cooldown, and fallbacks
  const fetchUpstream = async (endpoint: string, maxRetries = 2) => {
    const now = Date.now();
    // Cache TTL: 60s for health, 5 minutes for predictions/games/record/sports data
    const ttlMs = endpoint === "/health" ? 60_000 : 300_000;

    const cached = upstreamCache.get(endpoint);
    // 1. If cache is fresh, return immediately without outbound HTTP call
    if (cached && (now - cached.timestamp < ttlMs)) {
      return cached.data;
    }

    // 2. If rate-limited recently (429 cooldown active), serve cached data or fallback without hammering upstream
    const cooldownEnd = rateLimitCooldowns.get(endpoint) || 0;
    if (now < cooldownEnd) {
      if (cached) {
        return cached.data;
      }
      const fallback = getEndpointDefaultFallback(endpoint);
      if (fallback !== null) return fallback;
    }

    // 3. Deduplicate concurrent in-flight requests for the same endpoint
    if (inFlightUpstream.has(endpoint)) {
      return inFlightUpstream.get(endpoint);
    }

    const task = (async () => {
      let lastError: any = null;

      for (let attempt = 0; attempt <= maxRetries; attempt++) {
        try {
          const targetUrl = `https://prop-edge-api.onrender.com${endpoint}`;
          const controller = new AbortController();
          const timeout = setTimeout(() => controller.abort(), 12000);

          const fetchRes = await fetch(targetUrl, {
            cache: "no-store",
            signal: controller.signal,
            headers: {
              "Accept": "application/json",
              "User-Agent": "PropEdgeProxy/1.0"
            }
          });
          clearTimeout(timeout);

          if (fetchRes.status === 429) {
            // Upstream rate limit: back off and do not retry immediately
            rateLimitCooldowns.set(endpoint, Date.now() + 60_000);
            console.warn(`[Proxy Server] Upstream rate limit (429) for ${endpoint}. Cooldown set for 60s.`);
            if (cached) {
              return cached.data;
            }
            const fallback = getEndpointDefaultFallback(endpoint);
            if (fallback !== null) return fallback;
            throw new Error(`Upstream status 429`);
          }

          if (fetchRes.status === 502 || fetchRes.status === 503 || fetchRes.status === 504) {
            if (attempt < maxRetries) {
              // Wait for cold start backoff
              await new Promise((r) => setTimeout(r, (attempt + 1) * 1500));
              continue;
            }
            console.warn(`[Proxy Server] Upstream status ${fetchRes.status} for ${endpoint}`);
            if (cached) {
              return cached.data;
            }
            const fallback = getEndpointDefaultFallback(endpoint);
            if (fallback !== null) return fallback;
            throw new Error(`Upstream status ${fetchRes.status}`);
          }

          if (!fetchRes.ok) {
            throw new Error(`Upstream status ${fetchRes.status}`);
          }

          const data = await fetchRes.json();
          upstreamCache.set(endpoint, { timestamp: Date.now(), data });
          rateLimitCooldowns.delete(endpoint);
          persistCacheToDisk();
          return data;
        } catch (err: any) {
          lastError = err;
          if (attempt < maxRetries && !String(err?.message || "").includes("429")) {
            await new Promise((r) => setTimeout(r, 1200));
          }
        }
      }

      // If all attempts failed or timed out, return cached data
      if (cached) {
        console.info(`[Proxy Server] Serving cached data for ${endpoint} after upstream issue: ${lastError?.message || lastError}`);
        return cached.data;
      }

      const fallback = getEndpointDefaultFallback(endpoint);
      if (fallback !== null) {
        console.info(`[Proxy Server] Serving fallback default for ${endpoint}`);
        return fallback;
      }

      throw lastError || new Error(`Failed to fetch ${endpoint} from upstream API`);
    })();

    inFlightUpstream.set(endpoint, task);
    try {
      return await task;
    } finally {
      inFlightUpstream.delete(endpoint);
    }
  };

  // API Route - Pitch Matchup Tensor Diagnostic Generator
  app.get("/api/pitch-matchup", (req, res) => {
    try {
      const hitter = (req.query.hitter as string) || "Aaron Judge";
      const pitcher = (req.query.pitcher as string) || "Spencer Strider";

      const tensorData = getPredictionTensor(hitter, pitcher);
      res.setHeader("Cache-Control", "no-cache, no-store, must-revalidate");
      res.json(tensorData);
    } catch (err: any) {
      res.status(500).json({ error: "Failed to evaluate pitch matchup", details: err.message });
    }
  });

  app.post("/api/pitch-matchup", (req, res) => {
    try {
      const { hitter, pitcher, pitcherArsenal, batterRv100 } = req.body;
      if (!hitter || !pitcher) {
        return res.status(400).json({ error: "hitter and pitcher names are required" });
      }

      const arsenal = pitcherArsenal || FEATURED_STARTERS[pitcher] || { FF: 0.50, SL: 0.35, CH: 0.15 };
      const rv100 = batterRv100 || FEATURED_BATTERS[hitter] || { FF: 1.5, SI: 1.0, SL: -0.8, CU: 0.5, CH: 0.0 };

      const result = evaluatePitchMatchup(hitter, pitcher, arsenal, rv100);
      res.json(result);
    } catch (err: any) {
      res.status(500).json({ error: "Failed to process custom pitch tensor simulation", details: err.message });
    }
  });

  // API Route - Phase 2 Probabilistic Bullpen Exposure Engine
  app.get("/api/bullpen-exposure", (req, res) => {
    try {
      const hitter = (req.query.hitter as string) || "Aaron Judge";
      const hitterHand = ((req.query.hand as string)?.toUpperCase() === "L" ? "L" : "R") as "R" | "L";
      const starter = (req.query.starter as string) || "Spencer Strider";
      const starterBf = parseFloat(req.query.bf as string) || 22.0;
      const team = (req.query.team as string)?.toUpperCase() || "NYY";

      const rv100 = FEATURED_BATTERS[hitter] || { FF: 2.45, SI: 1.8, SL: -1.2, CH: 0.1 };
      const arsenal = FEATURED_STARTERS[starter] || { FF: 0.58, SL: 0.35, CH: 0.07 };
      const bullpen = TEAM_BULLPENS[team] || TEAM_BULLPENS["NYY"];

      const exposureResult = calculateBullpenExposure(
        hitter,
        hitterHand,
        rv100,
        starter,
        starterBf,
        arsenal,
        bullpen
      );

      res.setHeader("Cache-Control", "no-cache, no-store, must-revalidate");
      res.json(exposureResult);
    } catch (err: any) {
      res.status(500).json({ error: "Failed to calculate bullpen exposure", details: err.message });
    }
  });

  // API Route - Generative 9-Man Lineup Markov Simulator
  app.get("/api/lineup-markov", (req, res) => {
    try {
      const team = (req.query.team as string)?.toUpperCase() || "NYY";
      const isHome = req.query.home === "true" || req.query.home === "1";
      const starterBf = parseFloat(req.query.bf as string) || 22.0;
      const bullpenObp = parseFloat(req.query.bullpen_obp as string) || 0.310;
      const numSims = parseInt(req.query.sims as string, 10) || 25000;

      const lineupObps = DEFAULT_LINEUP_OBPS[team] || DEFAULT_LINEUP_OBPS["NYY"];
      const sim = new LineupMarkovSimulatorTS(lineupObps, isHome, starterBf, bullpenObp);
      const summary = sim.calculatePaDistributions(numSims);

      res.setHeader("Cache-Control", "no-cache, no-store, must-revalidate");
      res.json(summary);
    } catch (err: any) {
      res.status(500).json({ error: "Failed to run Lineup Markov simulation", details: err.message });
    }
  });

  // Current independent pregame role evidence, published as-of with the
  // existing NFL numerical forecast. Never substitute stale or missing
  // role snapshots with a HIGH workload stability badge.
  app.get("/api/nfl-role-snapshot",async(_req,res)=>{
    try{
      const url="https://raw.githubusercontent.com/deshawnclark116-prog/mlb-picks2/main/docs/nfl_role_snapshot.json";
      const upstream=await fetch(url,{cache:"no-store",signal:AbortSignal.timeout(12000)});
      if(!upstream.ok)throw new Error("Role snapshot unavailable");
      const doc=await upstream.json();
      if(!doc||doc.schema!=="nfl-role-evidence-coverage-v1"||
         doc.status!=="PREGAME_RESEARCH_ROLE_SNAPSHOT"||
         !Array.isArray(doc.player_market_evidence))throw new Error("Role snapshot invalid");
      res.setHeader("Cache-Control","no-store, max-age=0");
      res.json(doc);
    }catch{
      res.setHeader("Cache-Control","no-store, max-age=0");
      res.json({status:"ROLE_EVIDENCE_UNAVAILABLE",player_market_evidence:[]});
    }
  });

  // Only the exact scheduled game may request live bookmaker availability.
  // The backend owns the bookmaker credentials and the 15-minute quota cache.
  app.get("/api/nfl-live-markets", async (req,res)=>{
    const home=typeof req.query.home==='string'?req.query.home.toUpperCase():'';
    const away=typeof req.query.away==='string'?req.query.away.toUpperCase():'';
    if(!/^[A-Z]{2,3}$/.test(home)||!/^[A-Z]{2,3}$/.test(away)||home===away)
      return res.status(400).json({status:'INVALID_MATCHUP',lines:[]});
    try{
      const params=new URLSearchParams({home,away});
      const url='https://prop-edge-api.onrender.com/nfl/live-markets?'+params.toString();
      const response=await fetch(url,{cache:'no-store',signal:AbortSignal.timeout(16000)});
      if(!response.ok)throw new Error('NFL quote source HTTP '+response.status);
      const payload=await response.json();
      res.setHeader('Cache-Control','no-store, max-age=0');
      return res.json(payload);
    }catch(e){
      res.setHeader('Cache-Control','no-store, max-age=0');
      return res.json({status:'ODDS_PROVIDER_UNAVAILABLE',lines:[]});
    }
  });

  // API Route - Proxy Predictions (enriched with pitch_tensor)
  app.get("/api/predictions", async (req, res) => {
    try {
      const data = await fetchUpstream("/predictions");
      if (Array.isArray(data)) {
        const enriched = data.map((pred: any) => {
          if (!pred.pitch_tensor && pred.player) {
            pred.pitch_tensor = getPredictionTensor(pred.player, pred.opposing_pitcher);
          }
          return pred;
        });
        res.setHeader("Cache-Control", "no-cache, no-store, must-revalidate");
        return res.json(enriched);
      }
      res.setHeader("Cache-Control", "no-cache, no-store, must-revalidate");
      res.json(data);
    } catch (error: any) {
      console.warn("[Proxy Server] Returning cached/fallback predictions after error:", error?.message || error);
      const fallback = upstreamCache.get("/predictions")?.data || [];
      res.setHeader("Cache-Control", "no-cache, no-store, must-revalidate");
      res.json(fallback);
    }
  });

  // Read-only new-engine feed; never falls back to the legacy Render route.
  app.get("/api/nfl-phase1-predictions", phase1Handler());

  // Updated NFL role-adjusted projections belong on the picks3 app.
  // Kept separate from immutable T24/T90 numbers and legacy selections.
  app.get("/api/nfl-role-research", nflRoleResearchHandler());
  app.get("/api/nfl-independent", nflIndependentHandler());
  app.get("/api/nhl-count-research", nhlCountResearchHandler());

  // Frozen 2026 opening-week team research from picks3; never proxy nonexistent Render NBA route.
  app.get("/api/nba-research", nbaResearchHandler());
  // First-seen NBA V2 played-player statistical research, NOT sports betting.
  app.get("/api/nba-player-research", nbaPlayerResearchHandler());
  // Daily genuine pre-tip NBA V2 originals, never modeled from postgame boxes.
  // Ranked NBA model candidates like NFL SYSTEM PICKS; no fabricated sportsbook bets.
  app.get("/api/nba-system-picks", nbaSystemPicksHandler());
  // Full original NBA V3 Phase1 player outcome distributions; NOT a promoted betting model.
  app.get("/api/nba-v3-shadow", nbaV3ShadowHandler());
  // Experimental single-model-per-market NBA board; never replaces current production picks.
  app.get("/api/nba-specialist", nbaSpecialistHandler());
  app.get("/api/nba-independent-shadow", nbaIndependentShadowHandler());
  app.get("/api/nba-rolling-research", nbaRollingResearchHandler());
  // Outcome grades for all original NBA rolling player stats, not betting targets.
  app.get("/api/nba-rolling-grades", nbaRollingGradeHandler());

  // Existing PR #30 five-league source-first research only; no bookmaker or player prop claims.
  app.get("/api/soccer-research", soccerResearchHandler());
  app.get("/api/soccer-forward-scorecard", soccerForwardStatusHandler());
  const soccerResearchAllowlist=(process.env.SOCCER_RESEARCH_PLAYER_IDS||'')
    .split(',').map(s=>s.trim()).filter(Boolean);
  const playerResearchForSoccer=soccerPlayerResearchHandler({
    key:process.env.STRIKERAPI_API_KEY,
    allowlist:soccerResearchAllowlist,
    maxProviderCallsPerDay:2
  });
  app.get("/api/soccer-player-research",playerResearchForSoccer);
  let soccerPilotFixtures:ReturnType<typeof parseSoccerPlayerCohort>=[];
  try{
    soccerPilotFixtures=parseSoccerPlayerCohort(process.env.SOCCER_PLAYER_RESEARCH_COHORT);
  }catch(err){console.error('Soccer player research cohort invalid; player board disabled',err);}
  app.get("/api/soccer-player-espn-board",soccerEspnPlayerBoardHandler());
  app.get("/api/soccer-player-board",soccerPlayerBoardHandler({
    cohort:soccerPilotFixtures,
    providerConfigured:!!process.env.STRIKERAPI_API_KEY,
    allowlist:soccerResearchAllowlist,
    researchHandler:playerResearchForSoccer
  }));

  // Read-only, independently verified upcoming fixtures for EVERY sport.
  // Not inferred from published picks, no sportsbook request or credit use.
  app.get("/api/upcoming-fixtures/:sport", upcomingFixturesHandler());

  // Verify original research artifacts; never fall back to Render classifiers.
  app.get("/api/model-projections/:sport", projectionFeedHandler());

  // API Route - Proxy NFL Predictions
  app.get("/api/nfl-predictions", async (req, res) => {
    try {
      const {document,origin}=await loadCurrentNfl();
      res.setHeader("Cache-Control", "no-cache, no-store, must-revalidate");
      res.setHeader("X-NFL-Forecast-Source",origin);
      res.json({...document,serving_origin:origin});
    } catch (error: any) {
      console.error("[Proxy Server] Error fetching NFL predictions:", error);
      res.status(502).json({ error: "Failed to fetch NFL predictions from upstream API", details: error.message });
    }
  });

  // API Route - Proxy CFB Predictions
  app.get("/api/cfb-predictions", async (req, res) => {
    try {
      const source = "https://raw.githubusercontent.com/deshawnclark116-prog/mlb-picks2/main/docs/cfb_predictions.json";
      const response = await fetch(source + "?t=" + Date.now(), {cache:"no-store", signal:AbortSignal.timeout(15000)});
      if (!response.ok) throw new Error("CFB published feed HTTP " + response.status);
      const data = await response.json();
      const generated = Date.parse(data.generated_at_utc);
      const now = Date.now();
      if (!Array.isArray(data.picks) || !Number.isFinite(generated) || generated > now + 300000 || now - generated > 72*3600000)
        throw new Error("CFB published feed missing or stale");
      data.picks = data.picks.filter((p:any) => Number.isFinite(Date.parse(p.kickoff_utc)) && Date.parse(p.kickoff_utc) > now && p.season === data.season && p.week === data.week);
      res.setHeader("X-CFB-Forecast-Source","github-published-current");
      res.setHeader("Cache-Control", "no-cache, no-store, must-revalidate");
      res.json(data);
    } catch (error: any) {
      console.warn("[Proxy Server] Returning cached/fallback CFB predictions after error:", error?.message || error);
      const fallback = upstreamCache.get("/cfb/predictions")?.data || getEndpointDefaultFallback("/cfb/predictions");
      res.setHeader("Cache-Control", "no-cache, no-store, must-revalidate");
      res.json(fallback);
    }
  });

  // API Route - Proxy Tennis Predictions
  app.get("/api/tennis-predictions", async (req, res) => {
    try {
      const data = await fetchUpstream("/tennis/predictions");
      res.setHeader("Cache-Control", "no-cache, no-store, must-revalidate");
      res.json(data);
    } catch (error: any) {
      console.warn("[Proxy Server] Returning cached/fallback tennis predictions after error:", error?.message || error);
      const fallback = upstreamCache.get("/tennis/predictions")?.data || getEndpointDefaultFallback("/tennis/predictions");
      res.setHeader("Cache-Control", "no-cache, no-store, must-revalidate");
      res.json(fallback);
    }
  });

  // API Route - Proxy NHL Predictions
  app.get("/api/nhl-predictions", async (req, res) => {
    try {
      const data = await fetchUpstream("/nhl/predictions");
      res.setHeader("Cache-Control", "no-cache, no-store, must-revalidate");
      res.json(data);
    } catch (error: any) {
      console.warn("[Proxy Server] Returning cached/fallback NHL predictions after error:", error?.message || error);
      const fallback = upstreamCache.get("/nhl/predictions")?.data || getEndpointDefaultFallback("/nhl/predictions");
      res.setHeader("Cache-Control", "no-cache, no-store, must-revalidate");
      res.json(fallback);
    }
  });

  // API Route - Proxy Games
  app.get("/api/games", async (req, res) => {
    try {
      const data = await fetchUpstream("/games");
      res.setHeader("Cache-Control", "no-cache, no-store, must-revalidate");
      res.json(data);
    } catch (error: any) {
      console.warn("[Proxy Server] Returning cached/fallback games after error:", error?.message || error);
      const fallback = upstreamCache.get("/games")?.data || getEndpointDefaultFallback("/games");
      res.setHeader("Cache-Control", "no-cache, no-store, must-revalidate");
      res.json(fallback);
    }
  });

  // API Route - Proxy Health
  app.get("/api/health", async (req, res) => {
    try {
      const data = await fetchUpstream("/health");
      res.setHeader("Cache-Control", "no-cache, no-store, must-revalidate");
      res.json(data);
    } catch (error: any) {
      console.warn("[Proxy Server] Returning cached/fallback health after error:", error?.message || error);
      const fallback = upstreamCache.get("/health")?.data || getEndpointDefaultFallback("/health");
      res.setHeader("Cache-Control", "no-cache, no-store, must-revalidate");
      res.json(fallback);
    }
  });

  // API Route - Proxy Record
  app.get("/api/record", async (req, res) => {
    try {
      const data = await fetchUpstream("/record");
      res.setHeader("Cache-Control", "no-cache, no-store, must-revalidate");
      res.json(data);
    } catch (error: any) {
      console.warn("[Proxy Server] Returning cached/fallback record after error:", error?.message || error);
      const fallback = upstreamCache.get("/record")?.data || getEndpointDefaultFallback("/record");
      res.setHeader("Cache-Control", "no-cache, no-store, must-revalidate");
      res.json(fallback);
    }
  });

  // Vite middleware for development or serving built assets for production
  if (process.env.NODE_ENV !== "production") {
    const vite = await createViteServer({
      server: { middlewareMode: true },
      appType: "spa",
    });
    app.use(vite.middlewares);
  } else {
    const distPath = path.join(process.cwd(), "dist");
    app.use(express.static(distPath));
    app.get("*", (req, res) => {
      res.sendFile(path.join(distPath, "index.html"));
    });
  }

  app.listen(PORT, "0.0.0.0", () => {
    console.log(`Server running on http://localhost:${PORT}`);
  });
}

startServer();
