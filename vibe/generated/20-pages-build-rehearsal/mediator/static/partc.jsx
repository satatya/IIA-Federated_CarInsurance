/**
 * Phase 3 (Part C) pages: context discovery across the agency databases and
 * the documents that go with it.
 *
 *   Context Search   a question (or the form) -> sub-queries pushed to six nodes, the context
 *                    they discover, the entities, findings, timeline and verified documents
 *   Linked Schema    each node's tables and the FK-PK edges the node discovered itself
 *   Rules (RDR)      the Ripple Down Rules that read questions, addresses and references
 *   Phase 3 Results  the measured evaluation
 *
 * Loaded after partb.jsx and before app.jsx; hooks are used as React.useState
 * (classic scripts share one global scope).
 */

function p3Api(path, body) {
    const opts = { method: body !== undefined ? 'POST' : 'GET', headers: { 'Content-Type': 'application/json' } };
    if (body !== undefined) opts.body = JSON.stringify(body);
    return fetch(window.location.origin + path, opts).then(async r => {
        let data = null;
        try { data = await r.json(); } catch (e) { data = null; }
        if (!r.ok) {
            const d = data && data.detail;
            throw new Error(typeof d === 'string' ? d : (d ? JSON.stringify(d) : `HTTP ${r.status}`));
        }
        return data;
    });
}

const P3_NODES = ['rto', 'insurance', 'police', 'camera', 'mot', 'web'];
const P3_NODE_LABEL = { rto: 'RTO', insurance: 'Insurance', police: 'Police', camera: 'Camera', mot: 'MoT', web: 'Web' };
const P3_TAG_CLASS = {
    PLATE: 'k', FIR: 'k', CHALLAN: 'k', CLAIM: 'k', POLICY: 'k', PHONE: 'k', PERSON: 'k',
    MODEL: 'v', MAKE: 'v', COLOUR: 'v', BODY: 'v', GANTRY: 'p', AREA: 'p', CITY: 'p',
    MONTH: 't', YEAR: 't', DATE: 't', RELTIME: 't', NUM: 't', NAME_CUE: 'c', STOP: 's', UNKNOWN: 's',
};

function P3Node({ node }) {
    return <span className={`p3-node p3-node-${node}`}>{P3_NODE_LABEL[node] || node}</span>;
}

function P3Sev({ s }) {
    const cls = { alert: 'badge-red', warn: 'badge-orange', info: 'badge-accent' }[s] || 'badge-neutral';
    return <span className={`badge ${cls}`}>{s}</span>;
}

function p3Fmt(n) { return n === undefined || n === null ? '—' : Number(n).toLocaleString('en-IN'); }

// ------------------------------------------------------------------
// The relationship graph: a small force layout, drawn as SVG
// ------------------------------------------------------------------
function P3Graph({ graph }) {
    const W = 860, H = 520;
    const layout = React.useMemo(() => {
        const nodes = (graph.nodes || []).slice(0, 70).map((n, i) => ({ ...n,
            x: W / 2 + 200 * Math.cos(i * 2.4), y: H / 2 + 160 * Math.sin(i * 2.4), vx: 0, vy: 0 }));
        const idx = {};
        nodes.forEach((n, i) => { idx[n.id] = i; });
        const merged = {};
        (graph.edges || []).filter(e => e.from in idx && e.to in idx).forEach(e => {
            const k = [e.from, e.to].sort().join('|');
            if (!merged[k]) merged[k] = { ...e, rels: [] };
            if (!merged[k].rels.includes(e.rel)) merged[k].rels.push(e.rel);
        });
        const edges = Object.values(merged).map(e => ({ ...e, rel: e.rels.join(' · ') }));
        for (let it = 0; it < 260; it++) {
            for (let a = 0; a < nodes.length; a++) {
                for (let b = a + 1; b < nodes.length; b++) {
                    let dx = nodes[a].x - nodes[b].x, dy = nodes[a].y - nodes[b].y;
                    const d2 = Math.max(dx * dx + dy * dy, 40);
                    const f = 2600 / d2;
                    const d = Math.sqrt(d2);
                    dx /= d; dy /= d;
                    nodes[a].vx += dx * f; nodes[a].vy += dy * f;
                    nodes[b].vx -= dx * f; nodes[b].vy -= dy * f;
                }
            }
            edges.forEach(e => {
                const a = nodes[idx[e.from]], b = nodes[idx[e.to]];
                const dx = b.x - a.x, dy = b.y - a.y;
                const d = Math.sqrt(dx * dx + dy * dy) || 1;
                const f = (d - 90) * 0.02;
                a.vx += dx / d * f; a.vy += dy / d * f;
                b.vx -= dx / d * f; b.vy -= dy / d * f;
            });
            nodes.forEach(n => {
                n.vx += (W / 2 - n.x) * 0.004; n.vy += (H / 2 - n.y) * 0.004;
                n.x += Math.max(-12, Math.min(12, n.vx)); n.y += Math.max(-12, Math.min(12, n.vy));
                n.vx *= 0.55; n.vy *= 0.55;
                n.x = Math.max(40, Math.min(W - 40, n.x)); n.y = Math.max(24, Math.min(H - 24, n.y));
            });
        }
        // fit whatever shape the simulation settled into to the canvas
        const xs = nodes.map(n => n.x), ys = nodes.map(n => n.y);
        const x0 = Math.min(...xs), x1 = Math.max(...xs), y0 = Math.min(...ys), y1 = Math.max(...ys);
        const sx = (W - 220) / Math.max(1, x1 - x0), sy = (H - 70) / Math.max(1, y1 - y0);
        const sc = Math.min(sx, sy, 3.5);
        const cx = (x0 + x1) / 2, cy = (y0 + y1) / 2;
        nodes.forEach(n => { n.x = W / 2 - 40 + (n.x - cx) * sc; n.y = H / 2 + (n.y - cy) * sc; });
        return { nodes, edges, idx };
    }, [graph]);
    if (!layout.nodes.length) return <div className="empty-state">No entities to draw.</div>;
    const color = { vehicle: '#5b8cff', person: '#2dd4a0', fir: '#f06060', claim: '#a78bfa', challans: '#f0a040', gantry: '#8892a8' };
    return (
        <svg viewBox={`0 0 ${W} ${H}`} className="p3-graph" role="img" aria-label="Relationships between the entities in the answer">
            {layout.edges.map((e, i) => {
                const a = layout.nodes[layout.idx[e.from]], b = layout.nodes[layout.idx[e.to]];
                return <g key={i}>
                    <line x1={a.x} y1={a.y} x2={b.x} y2={b.y} className="p3-edge" />
                    <text x={(a.x + b.x) / 2} y={(a.y + b.y) / 2 - 3} className="p3-edge-label">{e.rel.replace(/_/g, ' ').toLowerCase()}</text>
                </g>;
            })}
            {layout.nodes.map(n => (
                <g key={n.id} transform={`translate(${n.x},${n.y})`}>
                    <circle r={n.kind === 'vehicle' ? 9 : 6.5} fill={color[n.kind] || '#8892a8'} opacity={0.35 + 0.65 * Math.min(1, n.score || 0.3)} />
                    <text x={11} y={4} className="p3-node-label">{n.label}</text>
                </g>
            ))}
        </svg>
    );
}

// ------------------------------------------------------------------
// A document, opened from the answer
// ------------------------------------------------------------------
function P3DocModal({ doc, onClose }) {
    const [full, setFull] = React.useState(null);
    React.useEffect(() => {
        p3Api(`/api/v3/doc/${doc.node}/${encodeURIComponent(doc.doc_id)}`).then(setFull).catch(e => setFull({ error: e.message }));
    }, [doc]);
    const fileUrl = `/api/v3/doc/${doc.node}/${encodeURIComponent(doc.doc_id)}/file`;
    // A portal to <body>: the page's entry animation leaves a transform on an
    // ancestor, and a transformed ancestor would pin position:fixed to the page.
    return ReactDOM.createPortal(
        <div className="modal-overlay" onClick={onClose}>
            <div className="modal p3-doc-modal" onClick={e => e.stopPropagation()}>
                <h3>{doc.title}</h3>
                <div className="pb-sub"><P3Node node={doc.node} /> {doc.kind.replace(/_/g, ' ')} · {String(doc.created_at || '').slice(0, 16)} · {doc.doc_id}
                    {doc.ocr_conf ? <> · OCR confidence {doc.ocr_conf}</> : null}</div>
                {doc.mime === 'image/jpeg' && <img src={fileUrl} alt={doc.title} className="p3-doc-img" />}
                {doc.mime === 'application/pdf' && <iframe src={fileUrl} title={doc.title} className="p3-doc-pdf"></iframe>}
                {full === null ? <div className="loading-text"><span className="spinner"></span>Fetching from the {doc.node} node...</div> :
                    full.error ? <div className="empty-state">{full.error}</div> :
                        <>
                            {doc.mime !== 'text/plain' && <div className="pb-sub" style={{ marginTop: 8 }}>The text below is what the OCR read from the {doc.mime === 'application/pdf' ? 'scan' : 'photo'}; nobody typed it in.</div>}
                            <pre className="p3-doc-text">{full.text}</pre>
                            {(full.keys || []).length > 0 && <div className="pb-chips">{full.keys.map((k, i) =>
                                <span key={i} className="pb-chip">{k.key_type}: {k.key_value}</span>)}</div>}
                        </>}
                <div className="modal-actions"><button className="btn btn-outline" onClick={onClose}>Close</button></div>
            </div>
        </div>, document.body
    );
}

// ------------------------------------------------------------------
// Context Search
// ------------------------------------------------------------------
const P3_INTENTS = ['theft', 'accident', 'challan', 'claim', 'sighting', 'inspection', 'scrap'];

function P3SearchPage({ toast }) {
    const [q, setQ] = React.useState('');
    const [mode, setMode] = React.useState('ask');
    const [form, setForm] = React.useState({ plate: '', owner: '', fir: '', challan: '', claim: '', phone: '', intents: [], status: '', from: '', to: '' });
    const [examples, setExamples] = React.useState([]);
    const [busy, setBusy] = React.useState(false);
    const [res, setRes] = React.useState(null);
    const [tab, setTab] = React.useState('answer');
    const [doc, setDoc] = React.useState(null);

    React.useEffect(() => { p3Api('/api/v3/examples').then(d => setExamples(d.examples || [])).catch(() => {}); }, []);

    const run = (question) => {
        const body = mode === 'form' && !question ? { form: { ...form, status: form.status ? Object.fromEntries(form.intents.map(i => [i, form.status])) : {} } }
            : { question: question || q };
        if (!body.form && !body.question) return;
        if (question) { setQ(question); setMode('ask'); }
        setBusy(true); setRes(null);
        p3Api('/api/v3/ask', body).then(r => { setRes(r); setTab('answer'); })
            .catch(e => { toast && toast(e.message, 'error'); setRes({ ok: false, error: e.message }); })
            .finally(() => setBusy(false));
    };
    const set = (k, v) => setForm(f => ({ ...f, [k]: v }));
    const toggle = i => setForm(f => ({ ...f, intents: f.intents.includes(i) ? f.intents.filter(x => x !== i) : [...f.intents, i] }));

    return (
        <div className="page-enter">
            <div className="section-header">
                <h2>Context search across six databases</h2>
                <div className="section-desc">The question is read by Ripple Down Rules, turned into sub-queries, and pushed to the agency nodes.
                    Each node runs its part on its own database and walks its own foreign keys; only the related rows come back.
                    Keys found in one database are carried to the others, round by round; then each node's documents are searched with the context and verified here.</div>
            </div>
            <div className="card">
                <div className="card-body">
                    <div className="p3-mode">
                        <button className={`btn btn-sm ${mode === 'ask' ? 'btn-primary' : 'btn-ghost'}`} onClick={() => setMode('ask')}>Ask a question</button>
                        <button className={`btn btn-sm ${mode === 'form' ? 'btn-primary' : 'btn-ghost'}`} onClick={() => setMode('form')}>Use the form</button>
                    </div>
                    {mode === 'ask' ? (
                        <div className="p3-ask">
                            <input className="search-input" value={q} onChange={e => setQ(e.target.value)} placeholder="e.g. Stolen Grand i10 cars seen on cameras after the theft"
                                onKeyDown={e => { if (e.key === 'Enter') run(); }} aria-label="Question" />
                            <button className="btn btn-primary" onClick={() => run()} disabled={busy || !q.trim()}>{busy ? 'Federating…' : 'Ask'}</button>
                        </div>
                    ) : (
                        <div className="p3-form">
                            {[['plate', 'Plate'], ['owner', 'Owner name'], ['fir', 'FIR number'], ['challan', 'Challan number'], ['claim', 'Claim number'], ['phone', 'Phone']].map(([k, label]) =>
                                <label key={k} className="form-group"><span className="form-label">{label}</span>
                                    <input className="search-input" value={form[k]} onChange={e => set(k, e.target.value)} /></label>)}
                            <div className="form-group p3-span"><span className="form-label">What happened</span>
                                <div className="pb-chips">{P3_INTENTS.map(i => <button key={i} className={`pb-chip ${form.intents.includes(i) ? 'pb-chip-on' : ''}`} onClick={() => toggle(i)}>{i}</button>)}</div></div>
                            <label className="form-group"><span className="form-label">Status</span>
                                <select className="form-select" value={form.status} onChange={e => set('status', e.target.value)}>
                                    <option value="">any</option><option value="pending">pending</option><option value="paid">paid</option>
                                    <option value="settled">settled</option><option value="repudiated">repudiated</option></select></label>
                            <label className="form-group"><span className="form-label">From</span><input type="date" className="search-input" value={form.from} onChange={e => set('from', e.target.value)} /></label>
                            <label className="form-group"><span className="form-label">To</span><input type="date" className="search-input" value={form.to} onChange={e => set('to', e.target.value)} /></label>
                            <div className="p3-span"><button className="btn btn-primary" onClick={() => run()} disabled={busy}>{busy ? 'Federating…' : 'Search'}</button></div>
                        </div>
                    )}
                    {examples.length > 0 && <div className="p3-examples">
                        <span className="pb-sub">Try:</span>
                        {examples.map((e, i) => <button key={i} className="pb-chip pb-click" title={e.shows} onClick={() => run(e.q)}>{e.q}</button>)}
                    </div>}
                </div>
            </div>
            {busy && <div className="loading-text"><span className="spinner"></span>Sub-queries out to the nodes…</div>}
            {res && !res.ok && <div className="card"><div className="card-body">{res.error}
                {res.seed && <P3Reading seed={res.seed} />}</div></div>}
            {res && res.ok && <P3Answer res={res} tab={tab} setTab={setTab} openDoc={setDoc} />}
            {doc && <P3DocModal doc={doc} onClose={() => setDoc(null)} />}
        </div>
    );
}

function P3Reading({ seed, onToken }) {
    const k = seed.keys || {}, f = seed.filters || {};
    const toks = (seed.tokens || []).filter(t => t.kind !== 'PUNCT');
    return (
        <div className="p3-reading">
            <div className="p3-tokens">{toks.map((t, i) => {
                const base = (t.tag || '').split(':')[0];
                const cls = base === 'INTENT' ? 'i' : base === 'STATUS' ? 'st' : (P3_TAG_CLASS[base] || 's');
                return <span key={i} className={`p3-tok p3-tok-${cls} ${onToken ? 'pb-click' : ''}`} title={`rule ${t.rule || '-'}; path ${(t.trace || []).join(' ')}`}
                    onClick={onToken ? () => onToken(t, toks[i - 1]) : undefined}>
                    {t.text}<small>{t.tag}{t.rule ? ` · ${t.rule}` : ''}</small></span>;
            })}</div>
            <div className="p3-seed">
                {Object.entries(k).map(([kk, v]) => <span key={kk} className="pb-chip">{kk}: {v.join(', ')}</span>)}
                {Object.entries(f).map(([kk, v]) => <span key={kk} className="pb-chip">{kk}: {typeof v === 'object' ? v.value : v}</span>)}
                {(seed.intents || []).map(i => <span key={i} className="pb-chip pb-chip-on">{i}{seed.status && seed.status[i] ? `: ${seed.status[i]}` : ''}</span>)}
                {seed.window && <span className="pb-chip">{seed.window.from || '…'} → {seed.window.to || '…'}{seed.window_intent ? ` (for ${seed.window_intent})` : ''}</span>}
                {(seed.relations || []).map(r => <span key={r} className="pb-chip pb-chip-bad">{r.replace('_', ' ')}</span>)}
            </div>
            {(seed.notes || []).map((n, i) => <div key={i} className="pb-sub">{n}</div>)}
        </div>
    );
}

function P3Answer({ res, tab, setTab, openDoc }) {
    const docs = res.documents || { integrated: [], unverified: [], by_node: {}, stats: {} };
    const tabs = [['answer', 'Answer'], ['federation', `How it was federated (${res.trace.length} calls)`],
                  ['documents', `Documents (${(docs.integrated || []).length})`], ['graph', 'Relationships'], ['rows', `Context rows (${res.rows.length})`]];
    return (
        <>
            <div className="card">
                <div className="card-header">What the six databases say together</div>
                <div className="card-body">
                    <ul className="p3-summary">{res.summary.map((l, i) => <li key={i}>{l}</li>)}</ul>
                    <P3Reading seed={res.seed} />
                    <div className="pb-sub">Dates are read relative to the data's reference date, {res.reference_date}.</div>
                </div>
            </div>
            <div className="pb-tabs p3-tabs">{tabs.map(([id, label]) =>
                <button key={id} className={`btn btn-sm ${tab === id ? 'btn-primary' : 'btn-ghost'}`} onClick={() => setTab(id)}>{label}</button>)}</div>
            {tab === 'answer' && <P3AnswerTab res={res} openDoc={openDoc} />}
            {tab === 'federation' && <P3FederationTab res={res} />}
            {tab === 'documents' && <P3DocumentsTab docs={docs} openDoc={openDoc} />}
            {tab === 'graph' && <div className="card"><div className="card-header">Entities and how they are related</div>
                <div className="card-body"><P3Graph graph={res.graph} />
                    <div className="pb-sub">Blue: vehicles · green: people resolved across agencies · red: FIRs · purple: claims · orange: challans · grey: camera gantries.</div></div></div>}
            {tab === 'rows' && <P3RowsTab rows={res.rows} />}
        </>
    );
}

function P3AnswerTab({ res, openDoc }) {
    const docsFor = plate => ((res.documents || {}).integrated || []).filter(d => (d.about || []).includes(plate));
    return (
        <>
            {res.findings.length > 0 && <div className="card"><div className="card-header">Findings no single agency could make</div>
                <div className="card-body">{res.findings.slice(0, 30).map((f, i) =>
                    <div key={i} className={`p3-finding p3-finding-${f.severity}`}>
                        <P3Sev s={f.severity} /> <span className="p3-kind">{f.kind.replace(/_/g, ' ')}</span> {f.text}
                        <span className="p3-sources">{(f.sources || []).map(s => <P3Node key={s} node={s} />)}</span>
                    </div>)}</div></div>}
            <div className="p3-cols">
                <div className="card"><div className="card-header">Vehicles ({res.vehicles.length})</div>
                    <div className="card-body">{res.vehicles.slice(0, 12).map(v =>
                        <div key={v.plate} className={`p3-entity ${v.satisfies === false ? 'p3-dim' : ''}`}>
                            <div className="p3-entity-head"><span className="mono p3-plate">{v.plate}</span>
                                <span>{[v.colour && v.colour.toLowerCase(), v.make, v.model].filter(Boolean).join(' ') || (v.registered ? '' : 'not on the RTO register')}</span>
                                <span className="p3-score">{v.score.toFixed(2)}</span></div>
                            <div className="pb-sub">{v.agencies.map(a => <P3Node key={a} node={a} />)} {v.mentions} records
                                {v.written_as.length > 0 && <> · also written {v.written_as.slice(0, 4).join(', ')}</>}
                                {v.satisfies !== undefined && <> · {v.satisfies ? 'meets the condition' : 'does not meet the condition'}</>}</div>
                            {v.conflicts.map((c, i) => <div key={i} className="pb-sub p3-warn">{c}</div>)}
                            {docsFor(v.plate).length > 0 && <div className="pb-chips">{docsFor(v.plate).slice(0, 4).map(d =>
                                <button key={d.doc_id} className="pb-chip pb-click" onClick={() => openDoc(d)}>{d.kind.replace(/_/g, ' ')}</button>)}</div>}
                        </div>)}</div></div>
                <div className="card"><div className="card-header">People, resolved across agencies ({res.people.length})</div>
                    <div className="card-body">{res.people.slice(0, 12).map(p =>
                        <div key={p.id} className="p3-entity">
                            <div className="p3-entity-head"><b>{p.name}</b><span className="p3-score">{p.score.toFixed(2)}</span></div>
                            <div className="pb-sub">{p.agencies.map(a => <P3Node key={a} node={a} />)}
                                {p.aliases.length > 0 && <> also written {p.aliases.join(', ')}</>}
                                {p.phones.length > 0 && <> · {p.phones[0]}</>}{p.vehicles.length > 0 && <> · {p.vehicles.join(', ')}</>}</div>
                            {p.address_std && <div className="pb-sub">{p.address_std}</div>}
                        </div>)}
                        {res.matching && <div className="pb-sub" style={{ marginTop: 8 }}>Blocking compared {res.matching.blocking.candidate_pairs} of {res.matching.blocking.all_pairs} possible pairs of {res.matching.blocking.records} person records.</div>}
                    </div></div>
            </div>
            <div className="card"><div className="card-header">Timeline ({res.timeline.length} events)</div>
                <div className="card-body p3-timeline">{res.timeline.slice(0, 80).map((e, i) =>
                    <div key={i} className={`p3-event ${e.severity ? 'p3-event-' + e.severity : ''}`}>
                        <span className="p3-when mono">{String(e.when).slice(0, 10)}</span>
                        <P3Node node={e.node} />
                        <span className="p3-title">{e.title}</span>
                        <span className="pb-sub">{e.detail}{e.plates.length ? ` · ${e.plates.join(', ')}` : ''}</span>
                    </div>)}</div></div>
        </>
    );
}

function P3FederationTab({ res }) {
    const st = res.stats;
    const sel = res.selection;
    return (
        <>
            <div className="stats-row">
                <div className="stat-card accent"><div className="stat-value">{p3Fmt(st.rows_shipped)}</div><div className="stat-label">rows shipped to the mediator</div></div>
                <div className="stat-card"><div className="stat-value">{p3Fmt(st.rows_held_by_nodes.total)}</div><div className="stat-label">rows held by the nodes asked</div></div>
                <div className="stat-card"><div className="stat-value">{res.rounds.length}</div><div className="stat-label">rounds</div></div>
                <div className="stat-card"><div className="stat-value">{st.ms} ms</div><div className="stat-label">end to end</div></div>
            </div>
            {sel && <div className="card"><div className="card-header">Selection: conditions without a key</div>
                <div className="card-body"><table className="data-table"><thead><tr><th>Step</th><th>Node</th><th>Condition</th><th>Rows matching at the node</th><th>Plates kept</th></tr></thead>
                    <tbody>{sel.steps.map((s, i) => <tr key={i}><td>{s.step}{s.semi_join ? ' (semi-join)' : ''}</td><td><P3Node node={s.node} /></td><td>{s.label}</td>
                        <td>{p3Fmt(s.matched)}{s.error ? ` — ${s.error}` : ''}</td>
                        <td>{s.plates_kept !== undefined ? `${s.plates_kept}${s.restricted_by !== null && s.restricted_by !== undefined ? ` of ${s.restricted_by}` : ''}` : ''}</td></tr>)}</tbody></table>
                    <div className="pb-sub">Each node first estimates how many rows match (nothing is shipped); the most selective runs first and its plates restrict the next node.</div></div></div>}
            <div className="card"><div className="card-header">Rounds</div>
                <div className="card-body"><table className="data-table"><thead><tr><th>Round</th><th>Nodes asked</th><th>Anchors</th><th>Context rows so far</th><th>Strong keys found for the next round</th></tr></thead>
                    <tbody>{res.rounds.map(r => <tr key={r.round}><td>{r.round}</td><td>{r.nodes.map(n => <P3Node key={n} node={n} />)}</td><td>{r.anchors}</td><td>{r.rows_merged}</td>
                        <td>{Object.entries(r.new_keys).map(([k, v]) => `${k} ${v}`).join(', ') || 'none — stop'}</td></tr>)}</tbody></table></div></div>
            <div className="card"><div className="card-header">Every sub-query</div>
                <div className="card-body"><table className="data-table"><thead><tr><th>R</th><th>Node</th><th>Anchors sent</th><th>Rows examined at the node</th><th>Rows returned</th><th>Node time</th><th>Round trip</th><th>Keys in the answer</th></tr></thead>
                    <tbody>{res.trace.filter(e => e.round >= 1).map((e, i) => <tr key={i}>
                        <td>{e.round}</td><td><P3Node node={e.node} /></td>
                        <td>{(e.anchors || []).map((a, j) => <div key={j} className="pb-sub">{a.type}{a.n ? ` ×${a.n}` : ''}{a.label && a.type === 'filter' ? `: ${a.label}` : ''} (w {a.weight})</div>)}</td>
                        <td>{e.ok ? p3Fmt(e.rows_examined) : <span className="p3-warn">{e.error}</span>}</td><td>{p3Fmt(e.rows_returned)}</td>
                        <td>{e.node_ms !== undefined ? `${e.node_ms} ms` : ''}</td><td>{e.ms} ms</td>
                        <td className="pb-sub">{e.keys ? Object.entries(e.keys).map(([k, v]) => `${k} ${v}`).join(', ') : ''}</td></tr>)}</tbody></table>
                    <div className="pb-sub">"Rows examined" counts what the node's own SQL touched; only "rows returned" crossed the network. A node never ships a table.</div></div></div>
            <div className="card"><div className="card-header">The SQL one node ran</div>
                <div className="card-body">{(() => {
                    const e = res.trace.find(x => x.round === 1 && x.plan && x.plan.length);
                    if (!e) return <div className="empty-state">No plan recorded.</div>;
                    return <><div className="pb-sub"><P3Node node={e.node} /> round 1, first {e.plan.length} statements (parameters bound, never spliced):</div>
                        <pre className="p3-sql">{e.plan.map(p => `${p.sql}   -- ${p.rows} row(s)${p.count_only ? ', count only' : ''}`).join('\n')}</pre></>;
                })()}</div></div>
        </>
    );
}

function P3DocumentsTab({ docs, openDoc }) {
    return (
        <>
            <div className="card"><div className="card-header">Searched at the nodes</div>
                <div className="card-body">
                    <table className="data-table"><thead><tr><th>Node</th><th>Documents held</th><th>Candidates returned</th><th>Postings read</th><th>Terms used (rarest first)</th><th>Time</th></tr></thead>
                        <tbody>{Object.entries(docs.by_node || {}).map(([n, v]) => <tr key={n}><td><P3Node node={n} /></td>
                            <td>{p3Fmt((v.stats || {}).documents)}</td><td>{v.returned}</td><td>{p3Fmt((v.stats || {}).postings_read)}</td>
                            <td className="pb-sub">{((v.stats || {}).prefix_terms || []).join(', ')}{((v.stats || {}).skipped_common_terms || []).length ? ` (skipped as too common: ${v.stats.skipped_common_terms.join(', ')})` : ''}</td>
                            <td>{(v.stats || {}).ms} ms</td></tr>)}</tbody></table>
                    <div className="pb-sub">The query: keys {Object.entries((docs.query || {}).keys || {}).map(([k, v]) => `${k} ×${v.length}`).join(', ')}; words {((docs.query || {}).terms || []).map(t => t[0]).join(', ')}.</div>
                </div></div>
            <div className="card"><div className="card-header">Verified and integrated ({(docs.integrated || []).length})</div>
                <div className="card-body">{(docs.integrated || []).map(d => <P3DocRow key={d.node + d.doc_id} d={d} openDoc={openDoc} />)}
                    {!(docs.integrated || []).length && <div className="empty-state">No document passed verification.</div>}</div></div>
            {(docs.unverified || []).length > 0 && <div className="card"><div className="card-header">Ranked by a node but not verified against the context</div>
                <div className="card-body">{docs.unverified.map(d => <P3DocRow key={d.node + d.doc_id} d={d} openDoc={openDoc} dim />)}</div></div>}
        </>
    );
}

function P3DocRow({ d, openDoc, dim }) {
    return (
        <div className={`p3-doc ${dim ? 'p3-dim' : ''}`}>
            <div className="p3-entity-head">
                <P3Node node={d.node} /><button className="btn-link p3-doc-title" onClick={() => openDoc(d)}>{d.title}</button>
                <span className="pb-sub">{d.kind.replace(/_/g, ' ')} · {String(d.created_at || '').slice(0, 10)}{d.mime !== 'text/plain' ? ` · ${d.mime === 'application/pdf' ? 'scanned PDF, OCR' : 'photo, OCR'}` : ''}</span>
                <span className="p3-score">{d.score.toFixed(2)}</span>
            </div>
            <div className="pb-sub p3-snippet">{d.snippet}</div>
            <div className="pb-chips">{(d.evidence || []).map((x, i) => <span key={i} className="pb-chip">{x}</span>)}
                {(d.about || []).map(p => <span key={p} className="pb-chip pb-chip-on mono">{p}</span>)}</div>
            {(d.facts || []).map((f, i) => <div key={i} className={`pb-sub p3-fact p3-fact-${f.verdict.split(' ')[0]}`}>{f.verdict}: {f.fact}</div>)}
        </div>
    );
}

function P3RowsTab({ rows }) {
    const [node, setNode] = React.useState('');
    const shown = rows.filter(r => !node || r.node === node);
    return (
        <div className="card"><div className="card-header">The accumulated context, most relevant first</div>
            <div className="card-body">
                <div className="pb-chips"><button className={`pb-chip ${!node ? 'pb-chip-on' : ''}`} onClick={() => setNode('')}>all</button>
                    {P3_NODES.map(n => <button key={n} className={`pb-chip ${node === n ? 'pb-chip-on' : ''}`} onClick={() => setNode(n)}>{P3_NODE_LABEL[n]}</button>)}</div>
                <table className="data-table"><thead><tr><th>Score</th><th>Node</th><th>Table</th><th>Key</th><th>Round</th><th>Hop</th><th>Reached through</th></tr></thead>
                    <tbody>{shown.slice(0, 250).map((r, i) => <tr key={i}>
                        <td>{r.score.toFixed(3)}</td><td><P3Node node={r.node} /></td><td className="mono">{r.table}{r.role && r.role !== 'entity' ? <span className="pb-sub"> ({r.role})</span> : null}</td>
                        <td className="mono">{r.pk}</td><td>{r.round}</td><td>{r.hop}</td><td className="pb-sub">{r.via}</td></tr>)}</tbody></table>
                <div className="pb-sub">A row's score is its anchor's weight times a decay for every hop at the node and every round here, with a penalty for fan-out: this is what keeps the context related to the question.</div>
            </div></div>
    );
}

// ------------------------------------------------------------------
// Linked Schema
// ------------------------------------------------------------------
function P3SchemaPage({ toast }) {
    const [status, setStatus] = React.useState(null);
    const [node, setNode] = React.useState('police');
    const [g, setG] = React.useState(null);
    const load = () => p3Api('/api/v3/status').then(setStatus).catch(e => setStatus({ error: e.message }));
    React.useEffect(() => { load(); }, []);
    React.useEffect(() => { setG(null); p3Api(`/api/v3/graph/${node}`).then(setG).catch(e => setG({ error: e.message })); }, [node]);
    return (
        <div className="page-enter">
            <div className="section-header">
                <h2>Linked schema</h2>
                <div className="section-desc">Each agency database now holds its entities across several tables joined by foreign key to primary key.
                    The node reads its own declared foreign keys, and discovers the undeclared ones from the data (an inclusion dependency: every value of one column occurs in another table's key).
                    Nobody configures the joins the context walk follows.</div>
                <div className="section-actions"><button className="btn btn-outline btn-sm" onClick={load}>Refresh</button></div>
            </div>
            <div className="card"><div className="card-header">The six nodes</div>
                <div className="card-body">{!status ? <div className="loading-text"><span className="spinner"></span>Asking every node...</div> :
                    status.error ? <div className="empty-state">{status.error}</div> :
                        <table className="data-table"><thead><tr><th>Node</th><th>Where</th><th>Reachable</th><th>Tables</th><th>Rows</th><th>Documents</th><th>FK-PK edges</th></tr></thead>
                            <tbody>{P3_NODES.map(n => { const s = status.nodes[n] || {}; return <tr key={n} className="pb-click" onClick={() => setNode(n)}>
                                <td><P3Node node={n} /> {s.title}</td><td>{s.where}</td>
                                <td>{s.ok ? <span className="badge badge-green">yes</span> : <span className="badge badge-red" title={s.error}>no</span>}{s.warning ? <div className="pb-sub p3-warn">{s.warning}</div> : null}</td>
                                <td>{s.tables ? Object.keys(s.tables).length : '—'}</td><td>{p3Fmt(s.rows)}</td>
                                <td>{s.phase3 ? p3Fmt(s.phase3.documents) : '—'}</td><td>{s.phase3 ? s.phase3.edges : '—'}</td></tr>; })}</tbody></table>}
                </div></div>
            <div className="pb-tabs p3-tabs">{P3_NODES.filter(n => n !== 'web').concat(['web']).map(n =>
                <button key={n} className={`btn btn-sm ${node === n ? 'btn-primary' : 'btn-ghost'}`} onClick={() => setNode(n)}>{P3_NODE_LABEL[n]}</button>)}</div>
            {!g ? <div className="loading-text"><span className="spinner"></span>Asking the {node} node for its graph...</div> :
                g.error ? <div className="empty-state">{g.error}</div> :
                    <div className="card"><div className="card-header">{P3_NODE_LABEL[node]}: {Object.keys(g.tables).length} tables, {g.edges.length} FK-PK edges (discovered in {g.discovery_ms} ms)</div>
                        <div className="card-body">
                            <table className="data-table"><thead><tr><th>From</th><th></th><th>To (primary key)</th><th>How it is known</th></tr></thead>
                                <tbody>{g.edges.map((e, i) => <tr key={i}><td className="mono">{e.from}.{e.from_col}</td><td>→</td><td className="mono">{e.to}.{e.to_col}</td>
                                    <td>{e.kind === 'declared' ? 'declared (REFERENCES)' : <span className="badge badge-accent">discovered: {Math.round(e.containment * 100)}% of values contained</span>}</td></tr>)}</tbody></table>
                            <div className="p3-tables">{Object.entries(g.tables).map(([t, spec]) => {
                                const keys = Object.entries(g.keymap || {}).filter(([k, cols]) => cols.some(c => c[0] === t)).map(([k, cols]) => `${k}: ${cols.filter(c => c[0] === t).map(c => c[1]).join(', ')}`);
                                return <div key={t} className={`p3-table p3-role-${g.roles[t]}`}>
                                    <div className="p3-table-head"><span className="mono">{t}</span> <span className="pb-sub">{p3Fmt(spec.rows)} rows · {g.roles[t]}</span></div>
                                    <div className="p3-cols-list">{spec.columns.map(c => <div key={c.name} className="mono">{spec.pk.includes(c.name) ? '🔑 ' : ''}{c.name} <span className="pb-sub">{c.type}</span></div>)}</div>
                                    {keys.length > 0 && <div className="pb-sub">cross-database keys: {keys.join('; ')}</div>}
                                </div>; })}</div>
                            <div className="pb-sub">Roles are read off the schema: a <b>link</b> table has two or more foreign keys out (passing through it is not a hop); a <b>lookup</b> table is only referenced and holds no key or date (the walk reports it but never goes through it: two vehicles registered at the same office are not related by that).</div>
                        </div></div>}
        </div>
    );
}

// ------------------------------------------------------------------
// Rules (RDR)
// ------------------------------------------------------------------
function P3RulesPage({ toast }) {
    const [trees, setTrees] = React.useState(null);
    const [tree, setTree] = React.useState('QUESTION');
    const [text, setText] = React.useState('is it fine if my challan was paid?');
    const [parsed, setParsed] = React.useState(null);
    const [add, setAdd] = React.useState({ at: '', branch: 'except', feature: 'low', op: '==', value: '', feature2: '', op2: '==', value2: '', then: 'STOP', because: '' });
    const load = () => p3Api('/api/v3/rdr').then(setTrees).catch(e => setTrees({ error: e.message }));
    React.useEffect(() => { load(); }, []);
    const parse = () => p3Api(`/api/v3/parse?q=${encodeURIComponent(text)}`).then(setParsed).catch(e => toast && toast(e.message, 'error'));
    const submit = () => {
        const val = (op, v) => { if (op !== 'in') return v; try { return JSON.parse(v); } catch (e) { return v.split(',').map(x => x.trim()); } };
        const tests = [[add.feature, add.op, val(add.op, add.value)]];
        if (add.feature2) tests.push([add.feature2, add.op2, val(add.op2, add.value2)]);
        p3Api('/api/v3/rdr/rule', { tree, at: add.at, branch: add.branch, tests, then: add.then, because: add.because || text })
            .then(r => { toast && toast(`Rule ${r.added.id} added`, 'success'); load(); parse(); })
            .catch(e => toast && toast(e.message, 'error'));
    };
    if (!trees) return <div className="loading-text"><span className="spinner"></span>Loading the rules...</div>;
    if (trees.error) return <div className="empty-state">{trees.error}</div>;
    const t = trees[tree];
    return (
        <div className="page-enter">
            <div className="section-header">
                <h2>Ripple Down Rules</h2>
                <div className="section-desc">Each rule has a condition, a conclusion, an EXCEPT branch (tried when it fires) and an ELSE branch (tried when it does not). The last rule that fired decides;
                    the path is the trace. When a case comes out wrong, a rule is added where the walk ended, with the case that prompted it — nothing that was right can break.</div>
            </div>
            <div className="card"><div className="card-header">Try a case</div>
                <div className="card-body">
                    <div className="p3-ask"><input className="search-input" value={text} onChange={e => setText(e.target.value)} onKeyDown={e => { if (e.key === 'Enter') parse(); }} aria-label="Question to tag" />
                        <button className="btn btn-primary" onClick={parse}>Tag it</button></div>
                    {parsed && <P3Reading seed={parsed} onToken={(t, prev) => {
                        const last = (t.trace || []).slice(-1)[0] || '';
                        const id = last.replace(/[+-]$/, '');
                        setTree('QUESTION');
                        setAdd(a => ({ ...a, at: id, branch: last.endsWith('+') ? 'except' : 'else', feature: 'low', op: '==', value: t.text.toLowerCase(),
                                       feature2: prev ? 'prev.low' : '', op2: '==', value2: prev ? prev.text.toLowerCase() : '', because: text }));
                    }} />}
                    {parsed && <div className="pb-sub">Hover a word for its rule path. Click a word that is tagged wrongly: the form below is filled in to attach a rule where its walk ended
                        (an EXCEPT under a rule that fired wrongly, an ELSE after the last rule that failed), with this case as the cornerstone.</div>}
                </div></div>
            <div className="pb-tabs p3-tabs">{Object.keys(trees).map(n => <button key={n} className={`btn btn-sm ${tree === n ? 'btn-primary' : 'btn-ghost'}`} onClick={() => setTree(n)}>{n} ({trees[n].rules.length})</button>)}</div>
            <div className="card"><div className="card-header">{tree}: {t.description}</div>
                <div className="card-body p3-rules">{t.rules.map(r =>
                    <div key={r.id} className="p3-rule" style={{ marginLeft: r.depth * 22 }}>
                        <span className="mono p3-rule-id">{r.branch === 'except' ? 'except' : r.branch === 'else' ? 'else' : ''} {r.id}</span>
                        <span>if {r.if.join(' and ')} → <b>{r.then}</b></span>
                        {r.because && <span className="pb-sub"> because "{r.because}"</span>}
                    </div>)}</div></div>
            <div className="card"><div className="card-header">Add a rule (knowledge acquisition)</div>
                <div className="card-body p3-form">
                    <label className="form-group"><span className="form-label">Attach to rule</span><input className="search-input" value={add.at} onChange={e => setAdd({ ...add, at: e.target.value })} placeholder="e.g. Q3b" /></label>
                    <label className="form-group"><span className="form-label">Branch</span><select className="form-select" value={add.branch} onChange={e => setAdd({ ...add, branch: e.target.value })}><option value="except">except (it fired wrongly)</option><option value="else">else (it failed to fire)</option></select></label>
                    <label className="form-group p3-wide"><span className="form-label">Test</span><span className="p3-test">
                        <select className="form-select" value={add.feature} onChange={e => setAdd({ ...add, feature: e.target.value })}>{['low', 'prev.low', 'next.low', 'text', 'shape', 'kind', 'prev.tag', 'dicts', 'next.dicts'].map(x => <option key={x}>{x}</option>)}</select>
                        <select className="form-select" value={add.op} onChange={e => setAdd({ ...add, op: e.target.value })}>{['==', '!=', 'in', 'has', 're'].map(x => <option key={x}>{x}</option>)}</select>
                        <input className="search-input" value={add.value} onChange={e => setAdd({ ...add, value: e.target.value })} placeholder="value" /></span></label>
                    <label className="form-group p3-wide"><span className="form-label">And (optional)</span><span className="p3-test">
                        <select className="form-select" value={add.feature2} onChange={e => setAdd({ ...add, feature2: e.target.value })}><option value="">—</option>{['low', 'prev.low', 'next.low', 'shape', 'prev.tag', 'dicts', 'next.dicts'].map(x => <option key={x}>{x}</option>)}</select>
                        <select className="form-select" value={add.op2} onChange={e => setAdd({ ...add, op2: e.target.value })}>{['==', '!=', 'in', 'has', 're'].map(x => <option key={x}>{x}</option>)}</select>
                        <input className="search-input" value={add.value2} onChange={e => setAdd({ ...add, value2: e.target.value })} placeholder="value" /></span></label>
                    <label className="form-group"><span className="form-label">Then tag</span><input className="search-input" value={add.then} onChange={e => setAdd({ ...add, then: e.target.value })} /></label>
                    <label className="form-group p3-span"><span className="form-label">Cornerstone case (why)</span><input className="search-input" value={add.because} onChange={e => setAdd({ ...add, because: e.target.value })} placeholder={text} /></label>
                    <div className="p3-span"><button className="btn btn-primary" onClick={submit} disabled={!add.at || !add.value}>Add the rule</button>
                        <span className="pb-sub"> Saved to phase3/rules/added.json. For "in", list the words separated by commas.</span></div>
                </div></div>
        </div>
    );
}

// ------------------------------------------------------------------
// Phase 3 Results
// ------------------------------------------------------------------
function P3EvalPage() {
    const [ev, setEv] = React.useState(null);
    React.useEffect(() => { p3Api('/api/v3/evaluation').then(setEv).catch(e => setEv({ error: e.message })); }, []);
    if (!ev) return <div className="loading-text"><span className="spinner"></span>Loading the evaluation...</div>;
    if (ev.error) return <div className="empty-state">No evaluation yet. In the mediator folder run <span className="mono">python -m phase3.evaluate</span>. ({ev.error})</div>;
    const pct = x => x === undefined || x === null ? '—' : `${(x * 100).toFixed(1)}%`;
    const ctx = ev.context || {}, docs = ev.documents || {}, em = ev.entity_matching || {}, nl = ev.nlq || {}, scale = ev.scale || {}, sch = ev.schema || {};
    return (
        <div className="page-enter">
            <div className="section-header"><h2>Phase 3: measured</h2>
                <div className="section-desc">Every number comes from <span className="mono">python -m phase3.evaluate</span>, against gt_phase3.json (the truth the generator kept, never shipped). Generated {ev.generated}.</div></div>
            <div className="stats-row">
                <div className="stat-card accent"><div className="stat-value">{pct((ctx.pushdown || {}).precision)}</div><div className="stat-label">context precision (pushdown)</div></div>
                <div className="stat-card"><div className="stat-value">{pct((ctx.pushdown || {}).recall)}</div><div className="stat-label">context recall</div></div>
                <div className="stat-card"><div className="stat-value">{pct((docs.final || {}).p_at_5)}</div><div className="stat-label">documents P@5</div></div>
                <div className="stat-card"><div className="stat-value">{pct((em.final || {}).f1)}</div><div className="stat-label">person matching F1</div></div>
            </div>
            {Object.entries(ev.tables || {}).map(([title, t]) =>
                <div key={title} className="card"><div className="card-header">{title}</div>
                    <div className="card-body"><table className="data-table"><thead><tr>{t.columns.map(c => <th key={c}>{c}</th>)}</tr></thead>
                        <tbody>{t.rows.map((r, i) => <tr key={i}>{r.map((c, j) => <td key={j}>{c}</td>)}</tr>)}</tbody></table>
                        {t.note && <div className="pb-sub">{t.note}</div>}</div></div>)}
        </div>
    );
}
