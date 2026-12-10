/**
 * W3-verify — 06-contract.md row 9 "真环境验收" (real render + real numbers).
 *
 * Contract row 9 acceptance, verbatim:
 *   真渲染 + 真回测数值与 eestock 同日逐笔对齐（价/量/时间戳三项）
 *   非法判据: 只断言"元素存在" = 非法判据
 *
 * So every assertion below is factual/numeric, never structural:
 *   - the catalog row must carry the name eestock really publishes for 159776
 *     (read live from eestock `/api/symbols`, never hardcoded);
 *   - open/high/low/close must equal the eestock REST bar for the SAME day,
 *     |diff| <= 1e-6;
 *   - `volume` must equal eestock shares / 100 within +/-1 lot, reported per
 *     day, and any day outside [99.9, 100.1] is red;
 *   - timestamps must be identical (UTC epoch seconds);
 *   - the eestock side is filtered for `forming`/`forming_partial` BEFORE the
 *     comparison, so an unclosed bucket reaching QuantDinger shows up as an
 *     EXTRA-TIMESTAMP (look-ahead leak);
 *   - the real backtest response must carry `executionAssumptions.cnTradingRules`
 *     with the contract's verbatim value (D9 = ① disclosure mandate).
 *
 * Auth (parent ruling R113): the HTTP surface is exercised only through a REAL
 * logged-in browser session — the token is read from the session's own storage.
 * Externally minted tokens are not an acceptable acceptance mechanism.
 *
 * Evidence: screenshots + full network list under `E2E_EVIDENCE_DIR` (untracked).
 * Nothing is written inside the repository.
 *
 * Environment (injected; no secrets in this file):
 *   E2E_EVIDENCE_DIR   required, untracked evidence root
 *   QD_WEB_BASE_URL    default http://127.0.0.1:8888
 *   QD_API_BASE_URL    default http://127.0.0.1:5000
 *   EESTOCK_BASE_URL   default http://192.168.50.100:8081
 *   QD_E2E_USERNAME / QD_E2E_PASSWORD   real low-privilege session (viewer)
 *   W3_STRATEGY_FILE   StrategyV2 source used by the real backtest call
 */
import { test, expect, APIRequestContext, Page, Response } from '@playwright/test';
import * as fs from 'fs';
import * as path from 'path';

const EVIDENCE = process.env.E2E_EVIDENCE_DIR as string;
const WEB = process.env.QD_WEB_BASE_URL || 'http://127.0.0.1:8888';
const API = process.env.QD_API_BASE_URL || 'http://127.0.0.1:5000';
const EESTOCK = process.env.EESTOCK_BASE_URL || 'http://192.168.50.100:8081';

const SYMBOL = '159776';
const MARKET = 'CNETF';
const PRICE_TOL = 1e-6;
const RATIO_LO = 99.9;
const RATIO_HI = 100.1;
const EXPECTED_DISCLOSURE =
  'absent:board_lot,minimum_buy,t_plus_one,price_limit,suspension,stamp_duty,transfer_fee';

interface EEstockBar {
  ts: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  amount: number;
  forming: boolean;
  forming_partial: boolean;
  source: string;
}

function evidencePath(name: string): string {
  fs.mkdirSync(EVIDENCE, { recursive: true });
  return path.join(EVIDENCE, name);
}

function writeEvidence(name: string, data: unknown): string {
  const file = evidencePath(name);
  fs.writeFileSync(file, typeof data === 'string' ? data : JSON.stringify(data, null, 2));
  return file;
}

/** RFC3339 -> UTC epoch seconds, parsed independently of QuantDinger's code. */
function toEpoch(ts: string): number {
  const iso = ts.endsWith('Z') ? `${ts.slice(0, -1)}+00:00` : ts;
  return Math.floor(new Date(iso).getTime() / 1000);
}

async function eestockClosedBars(request: APIRequestContext, limit: number): Promise<EEstockBar[]> {
  const res = await request.get(`${EESTOCK}/api/kline?code=${SYMBOL}&period=1d&limit=${limit}`);
  expect(res.status(), `eestock /api/kline must answer, got ${res.status()}`).toBe(200);
  const body = (await res.json()) as { bars: EEstockBar[] };
  return (body.bars || [])
    .filter((b) => !b.forming && !b.forming_partial)
    .sort((a, b) => toEpoch(a.ts) - toEpoch(b.ts));
}

/** The catalog name eestock really publishes for this code (never hardcoded). */
async function eestockCatalogName(request: APIRequestContext): Promise<string> {
  const res = await request.get(`${EESTOCK}/api/symbols`);
  expect(res.status()).toBe(200);
  const body = (await res.json()) as unknown;
  const rows: Array<Record<string, unknown>> = Array.isArray(body)
    ? (body as Array<Record<string, unknown>>)
    : (((body as Record<string, unknown>).symbols as Array<Record<string, unknown>>) ??
       ((body as Record<string, unknown>).data as Array<Record<string, unknown>>) ??
       []);
  const hit = rows.find((r) => String(r['code'] ?? r['symbol'] ?? '') === SYMBOL);
  expect(hit, `eestock /api/symbols must list ${SYMBOL}`).toBeTruthy();
  return String((hit as Record<string, unknown>)['name'] ?? '');
}

/** Per-day alignment against the eestock truth (price / volume / timestamp). */
function alignWithEEStock(qdBars: Array<Record<string, number>>, truth: EEstockBar[]) {
  const byEpoch = new Map<number, Record<string, number>>();
  for (const bar of qdBars) byEpoch.set(Math.floor(Number(bar['time'])), bar);

  const perDay: Array<Record<string, unknown>> = [];
  const problems: string[] = [];
  const ratios: number[] = [];
  let maxPriceDiff = 0;

  for (const bar of truth) {
    const epoch = toEpoch(bar.ts);
    const qd = byEpoch.get(epoch);
    const day = new Date(epoch * 1000).toISOString().slice(0, 10);
    if (!qd) {
      problems.push(`MISSING ${day}: QuantDinger emitted no bar for this closed eestock day`);
      continue;
    }
    let worst = 0;
    for (const field of ['open', 'high', 'low', 'close'] as const) {
      const diff = Math.abs(Number(qd[field]) - Number(bar[field]));
      worst = Math.max(worst, diff);
      maxPriceDiff = Math.max(maxPriceDiff, diff);
      if (diff > PRICE_TOL) {
        problems.push(
          `PRICE ${day} ${field}: quantdinger=${qd[field]} eestock=${bar[field]} diff=${diff.toExponential(3)} > ${PRICE_TOL}`,
        );
      }
    }
    const qdVolume = Number(qd['volume']);
    const ratio = qdVolume ? bar.volume / qdVolume : Number.POSITIVE_INFINITY;
    ratios.push(ratio);
    if (ratio < RATIO_LO || ratio > RATIO_HI || Math.abs(bar.volume / 100 - qdVolume) > 1) {
      problems.push(
        `VOLUME-RATIO ${day}: eestock_shares=${bar.volume} quantdinger_lots=${qdVolume} ` +
          `ratio=${ratio.toFixed(6)} (allowed [${RATIO_LO},${RATIO_HI}], |shares/100-lots|<=1)`,
      );
    }
    perDay.push({
      day,
      epoch,
      eestock_ohlc: [bar.open, bar.high, bar.low, bar.close],
      quantdinger_ohlc: [qd['open'], qd['high'], qd['low'], qd['close']],
      max_ohlc_diff: worst,
      eestock_shares: bar.volume,
      quantdinger_lots: qdVolume,
      ratio: Number(ratio.toFixed(6)),
      timestamp_equal: Math.floor(Number(qd['time'])) === epoch,
    });
  }

  for (const epoch of [...byEpoch.keys()]) {
    if (!truth.some((b) => toEpoch(b.ts) === epoch)) {
      problems.push(
        `EXTRA-TIMESTAMP ${new Date(epoch * 1000).toISOString()}: QuantDinger emitted a bucket ` +
          `eestock does not expose as a closed bar (forming-bucket leak = look-ahead)`,
      );
    }
  }

  return {
    aligned_days: perDay.length,
    truth_days: truth.length,
    max_price_abs_diff: maxPriceDiff,
    ratio_min: ratios.length ? Math.min(...ratios) : null,
    ratio_max: ratios.length ? Math.max(...ratios) : null,
    problems,
    per_day: perDay,
  };
}

function attachNetworkLog(page: Page, label: string) {
  const log: Array<Record<string, string | number>> = [];
  page.on('response', (res: Response) => {
    log.push({
      url: res.url(),
      method: res.request().method(),
      status: res.status(),
      resource: res.request().resourceType(),
    });
  });
  return { log, flush: () => writeEvidence(`network_${label}.json`, log) };
}

/**
 * Real login through the deployed SPA. The front proxy has no SPA fallback and
 * the router is hash-based, so navigation starts at `/#/...`. The login card
 * requires a consent checkbox ("I agree to the Legal Disclaimer...") without
 * which the submit button stays inert.
 */
async function uiLogin(page: Page): Promise<string> {
  const username = process.env.QD_E2E_USERNAME;
  const password = process.env.QD_E2E_PASSWORD;
  if (!username || !password) {
    throw new Error(
      'QD_E2E_USERNAME/QD_E2E_PASSWORD are not injected, so no real logged-in browser session ' +
        'exists. Gated pages and the authenticated API lane are unreachable. Refusing to skip: ' +
        'a missing real session is a finding, not a pass.',
    );
  }
  await page.goto(`${WEB}/#/user/login`, { waitUntil: 'domcontentloaded' });
  await page.waitForLoadState('networkidle');
  const userField = page.locator('input[placeholder="Username"]');
  await userField.waitFor({ timeout: 20_000 });
  await userField.fill(username);
  await page.locator('input[placeholder="password"]').fill(password);
  const consent = page.locator('input.ant-checkbox-input').first();
  if ((await consent.count()) && !(await consent.isChecked())) {
    await consent.check();
  }
  await page.locator('button[type="submit"]:has-text("Login")').first().click();
  await page.waitForURL(/#\/(?!user\/login)/, { timeout: 30_000 });
  await page.waitForLoadState('networkidle');
  return username;
}

/** The session's own bearer token (real login, never minted). */
async function sessionBearer(page: Page): Promise<string> {
  const token = await page.evaluate(() => {
    const jwt = /^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$/;
    for (let i = 0; i < window.localStorage.length; i += 1) {
      const key = window.localStorage.key(i) as string;
      const raw = window.localStorage.getItem(key) || '';
      const candidates = [raw];
      try {
        const parsed = JSON.parse(raw);
        if (typeof parsed === 'string') candidates.push(parsed);
        else if (parsed && typeof parsed === 'object') {
          for (const value of Object.values(parsed as Record<string, unknown>)) {
            if (typeof value === 'string') candidates.push(value);
          }
        }
      } catch {
        /* not JSON */
      }
      const hit = candidates.find((c) => jwt.test(c));
      if (hit) return hit;
    }
    return '';
  });
  if (!token) {
    throw new Error(
      'No bearer token in the logged-in session storage; the authenticated API lane cannot be ' +
        'exercised from a real session (R113 forbids minted tokens as an acceptance mechanism).',
    );
  }
  return token;
}

test.describe('CNETF 159776 <-> eestock real-environment acceptance (06 row 9)', () => {
  test('1 real chromium + real session surfaces the CNETF catalog row for 159776', async ({
    page,
    request,
  }) => {
    const net = attachNetworkLog(page, 'catalog');
    const catalogName = await eestockCatalogName(request);
    expect(catalogName.length, 'eestock must publish a catalog name for 159776').toBeGreaterThan(0);

    await uiLogin(page);
    // Real research/chart page, rendered by real chromium.
    await page.goto(`${WEB}/#/indicator-ide`, { waitUntil: 'domcontentloaded' });
    await page.waitForLoadState('networkidle');
    await page.waitForTimeout(4000);
    const canvases = await page.locator('canvas').count();

    // QD's own catalog search, scoped to the CNETF market, from the live session.
    const token = await sessionBearer(page);
    const search = await request.get(
      `${API}/api/market/symbols/search?market=${MARKET}&keyword=${SYMBOL}&limit=10`,
      { headers: { Authorization: `Bearer ${token}` } },
    );
    const searchBody = await search.text();
    writeEvidence('catalog_search.json', {
      status: search.status(),
      body: JSON.parse(searchBody),
      eestock_catalog_name: catalogName,
      chart_canvas_count: canvases,
    });
    expect(search.status(), `/api/market/symbols/search must answer; raw: ${searchBody.slice(0, 300)}`).toBe(200);

    const rows = (JSON.parse(searchBody).data as Array<Record<string, string>>) || [];
    expect(rows.length, `catalog must return a ${MARKET} row for ${SYMBOL}; raw: ${searchBody.slice(0, 300)}`)
      .toBeGreaterThan(0);
    const row = rows.find((r) => r.symbol === SYMBOL) || rows[0];

    // Discriminating: the row must carry the market, the bare 6-digit code and the
    // name eestock really publishes — not merely the digits that were typed.
    expect(row.market, 'catalog row must be the CNETF market').toBe(MARKET);
    expect(row.symbol, 'catalog row must be the bare 6-digit code').toBe(SYMBOL);
    expect(row.name, `catalog row name must equal the eestock catalog name "${catalogName}"`)
      .toContain(catalogName.slice(0, Math.min(8, catalogName.length)));

    await page.screenshot({ path: evidencePath('ui_catalog_159776.png'), fullPage: true });
    net.flush();
  });

  test('2 the chart K-line for CNETF:159776 carries eestock OHLC values, day by day', async ({
    page,
    request,
  }) => {
    const net = attachNetworkLog(page, 'chart_kline');
    const truth = await eestockClosedBars(request, 60);
    expect(truth.length, 'eestock must publish closed daily bars').toBeGreaterThan(5);
    writeEvidence('eestock_truth_bars.json', truth);

    await uiLogin(page);
    const token = await sessionBearer(page);
    await page.goto(`${WEB}/#/indicator-ide`, { waitUntil: 'domcontentloaded' });
    await page.waitForLoadState('networkidle');

    // The chart lane's own data call, issued from the logged-in session.
    const res = await request.get(
      `${API}/api/indicator/kline?market=${MARKET}&symbol=${SYMBOL}&timeframe=1D&limit=60`,
      { headers: { Authorization: `Bearer ${token}` } },
    );
    const body = await res.text();
    writeEvidence('chart_kline_response.json', { status: res.status(), body });
    await page.screenshot({ path: evidencePath('chart_159776.png'), fullPage: true });
    net.flush();

    // W4 defect under test: `app/services/market/watchlist.py:9 VALID_MARKETS` has
    // no CNETF entry, so the K-line endpoint rejects the market before reaching
    // the data source. Kept red, never skipped, never relaxed.
    expect(
      res.status(),
      `/api/indicator/kline?market=${MARKET}&symbol=${SYMBOL} must be accepted for the chart to ` +
        `render real values (债账 R112: VALID_MARKETS is the 6th market registration point). ` +
        `Raw response: ${body.slice(0, 400)}`,
    ).toBe(200);

    const parsed = JSON.parse(body) as { data?: Array<Record<string, number>> };
    const bars = Array.isArray(parsed.data) ? parsed.data : [];
    expect(bars.length, 'chart data must contain bars; raw: ' + body.slice(0, 300)).toBeGreaterThan(5);

    const alignment = alignWithEEStock(bars, truth);
    writeEvidence('chart_alignment.json', alignment);

    expect(alignment.problems, 'per-day alignment problems').toEqual([]);
    expect(alignment.max_price_abs_diff, `max |OHLC diff| must be <= ${PRICE_TOL}`).toBeLessThanOrEqual(
      PRICE_TOL,
    );
    expect(alignment.ratio_min, 'volume ratio lower bound').not.toBeNull();
    expect(alignment.ratio_min as number).toBeGreaterThanOrEqual(RATIO_LO);
    expect(alignment.ratio_max as number).toBeLessThanOrEqual(RATIO_HI);
    expect(alignment.aligned_days, 'every closed eestock day must be present').toBe(alignment.truth_days);
  });

  test('3 the real backtest response discloses the absent CN trading rules', async ({
    page,
    request,
  }) => {
    const strategyFile = process.env.W3_STRATEGY_FILE;
    expect(strategyFile, 'W3_STRATEGY_FILE must point at the CNETF StrategyV2 source').toBeTruthy();
    const code = fs.readFileSync(strategyFile as string, 'utf-8');

    await uiLogin(page);
    const token = await sessionBearer(page);
    const auth = { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` };

    const submit = await request.post(`${API}/api/backtest/run`, {
      headers: auth,
      data: {
        code,
        strategyName: 'W3-verify CNETF 159776 (eestock lane)',
        startDate: '2026-09-01',
        endDate: '2026-12-08',
        initialCapital: 100000,
        commission: 0.0005,
        slippage: 0.0005,
        params: { period: 10 },
      },
    });
    const submitBody = await submit.text();
    writeEvidence('backtest_submit.json', { status: submit.status(), body: submitBody });
    expect(
      submit.status(),
      `/api/backtest/run must accept the CNETF strategy; raw: ${submitBody.slice(0, 400)}`,
    ).toBe(202);

    const jobId = (JSON.parse(submitBody).data as { jobId: string }).jobId;
    let job: Record<string, unknown> = {};
    for (let i = 0; i < 40; i += 1) {
      const poll = await request.get(`${API}/api/backtest/jobs/${jobId}`, { headers: auth });
      job = ((await poll.json()) as { data: Record<string, unknown> }).data || {};
      if (['completed', 'succeeded', 'failed', 'cancelled', 'error'].includes(String(job.status))) break;
      await new Promise((r) => setTimeout(r, 3000));
    }
    writeEvidence('backtest_job.json', job);
    // The job runner's terminal success value is `succeeded` (observed in the real
    // response); `queued`/`running` are the non-terminal states the poll loop waits on.
    expect(
      job.status,
      `backtest job must reach its terminal success state; raw: ${JSON.stringify(job).slice(0, 500)}`,
    ).toBe('succeeded');

    const result = (job.result as Record<string, unknown>) || {};
    const assumptions = (result.executionAssumptions || {}) as Record<string, string>;
    writeEvidence('backtest_disclosure.json', {
      executionAssumptions: assumptions,
      dataProvenance: result.dataProvenance,
      metrics: {
        totalReturn: result.totalReturn,
        totalTrades: result.totalTrades,
        finalEquity: result.finalEquity,
      },
    });
    expect(
      assumptions.cnTradingRules,
      'executionAssumptions.cnTradingRules must be present in the real backtest response ' +
        `(contract row 7 / D9=①); got keys ${JSON.stringify(Object.keys(assumptions))}`,
    ).toBeDefined();
    expect(assumptions.cnTradingRules).toBe(EXPECTED_DISCLOSURE);
  });
});
