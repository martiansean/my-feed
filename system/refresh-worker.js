// Cloudflare Worker: lets any visitor's Refresh start the "Update news" workflow.
// The GitHub token is the Worker's secret GITHUB_TOKEN. Never write it in this file.
const SITE = 'https://martiansean.github.io';
const DATA = SITE + '/my-feed/system/data/now.json';
const FLOW = 'https://api.github.com/repos/martiansean/my-feed/actions/workflows/update.yml';
const GAP = 5 * 60 * 1000; // at most one update in this time, shared by everyone

export default {
  async fetch(request, env) {
    const headers = {'Access-Control-Allow-Origin': SITE, 'Cache-Control': 'no-store', Vary: 'Origin'};
    const reply = (state, status = 200) => Response.json({state}, {status, headers});
    if (request.headers.get('Origin') !== SITE) return reply('forbidden', 403);
    if (request.method === 'OPTIONS') return new Response(null, {status: 204, headers: {...headers, 'Access-Control-Allow-Methods': 'POST'}});
    if (request.method !== 'POST') return reply('use POST', 405);
    const github = (path, init) => fetch(FLOW + path, {...init, headers: {
      Authorization: `Bearer ${env.GITHUB_TOKEN}`, Accept: 'application/vnd.github+json', 'User-Agent': 'news-refresh'}});
    try {
      const now = await fetch(`${DATA}?v=${Date.now()}`);
      if (now.ok && Date.now() - (await now.json()).at * 1000 < GAP) return reply('fresh');
      const list = await github('/runs?per_page=1');
      if (!list.ok) return reply(`github ${list.status}`, 502);
      const last = (await list.json()).workflow_runs[0];
      if (last && last.status !== 'completed') return reply('running');
      if (last && Date.now() - Date.parse(last.created_at) < GAP) return reply(last.conclusion === 'success' ? 'running' : 'failed', last.conclusion === 'success' ? 200 : 502);
      const run = await github('/dispatches', {method: 'POST', body: '{"ref":"main"}'});
      return run.ok ? reply('started') : reply(`github ${run.status}`, 502);
    } catch {
      return reply('error', 502);
    }
  },
};
