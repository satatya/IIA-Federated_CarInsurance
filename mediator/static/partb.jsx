/**
 * Part B pages: approximate matching and data cleansing under noise.
 *
 *   Plate Match    a noisy plate (typed or an image) -> every vehicle it may be, and back again
 *   Data Quality   every anomaly in the recorded data, the repair, the evidence, the audit log
 *   Camera Reads   insert, modify and delete roadside reads live
 *   Algorithm      why this combination of algorithms: the measured evidence
 *   Vibe Coding    the prompts, the generated code, and what we changed in it
 *
 * Loaded before app.jsx. React hooks are used as React.useState and so on:
 * a top-level `const { useState } = React` here would collide with app.jsx's,
 * because classic scripts share one global scope.
 */

// ------------------------------------------------------------------
// Helpers
// ------------------------------------------------------------------

function pbApi(path, body, method) {
    const opts = { method: method || (body !== undefined ? 'POST' : 'GET'),
                   headers: { 'Content-Type': 'application/json' } };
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

function pbPct(p, digits) {
    if (p === null || p === undefined) return '—';
    return `${(p * 100).toFixed(digits === undefined ? 1 : digits)}%`;
}

function pbFileToDataUrl(file) {
    return new Promise((resolve, reject) => {
        const fr = new FileReader();
        fr.onload = () => resolve(fr.result);
        fr.onerror = reject;
        fr.readAsDataURL(file);
    });
}

async function pbUrlToDataUrl(url) {
    const blob = await fetch(url).then(r => r.blob());
    return pbFileToDataUrl(blob);
}

const PB_CODES = {
    A1: 'Camera plate misread', A2: 'Read matches no registered vehicle', A3: 'Context conflict (clone / repaint)',
    A4: 'Agency plate matches no registered vehicle', A5: 'Format anomaly', A6: 'Invalid value',
    A7: 'Duplicate record', A8: 'Cross-source particulars disagree', A9: 'Stale correction',
};

let PB_CATALOG = null;
function usePBCatalog() {
    const [cat, setCat] = React.useState(PB_CATALOG);
    React.useEffect(() => {
        if (PB_CATALOG) return;
        pbApi('/api/v2/catalog').then(c => { PB_CATALOG = c; setCat(c); }).catch(() => {});
    }, []);
    return cat;
}

function PBProb({ p }) {
    const v = Math.max(0, Math.min(1, p || 0));
    const color = v >= 0.9 ? 'var(--green)' : v >= 0.5 ? 'var(--orange)' : 'var(--text-muted)';
    return (
        <div className="pb-prob">
            <div className="pb-prob-bar"><div style={{ width: `${v * 100}%`, background: color }}></div></div>
            <span className="mono">{pbPct(p)}</span>
        </div>
    );
}

function PBDecision({ d }) {
    const map = { AUTO: ['green', 'AUTO'], REVIEW: ['orange', 'REVIEW'], ABSTAIN: ['accent', 'ABSTAIN'],
                  FINDING: ['neutral', 'FINDING'], DECIDED: ['neutral', 'DECIDED'] };
    const [type, label] = map[d] || ['neutral', d || '—'];
    return <Badge type={type}>{label}</Badge>;
}

function PBFrame({ src, height }) {
    if (!src) return <span style={{ opacity: 0.5, fontSize: '0.75rem' }}>no image</span>;
    const url = src.startsWith('data:') || src.startsWith('http') || src.startsWith('/') ? src : `/${src}`;
    return <a href={url} target="_blank" rel="noreferrer"><img className="pb-frame" style={{ height: height || 34 }} src={url} alt="plate" /></a>;
}

function PBContextInputs({ ctx, setCtx, catalog }) {
    const cat = catalog || { colours: [], makes: [], models: [], types: [] };
    const models = cat.models.map(s => s.split('|')).filter(([mk]) => !ctx.make || mk === ctx.make);
    const set = (k, v) => setCtx(Object.assign({}, ctx, { [k]: v || null }));
    return (
        <div className="pb-ctx">
            <select className="form-select" value={ctx.colour || ''} onChange={e => set('colour', e.target.value)}>
                <option value="">colour: not seen</option>
                {cat.colours.map(c => <option key={c} value={c}>{c}</option>)}
            </select>
            <select className="form-select" value={ctx.make || ''} onChange={e => setCtx(Object.assign({}, ctx, { make: e.target.value || null, model: null }))}>
                <option value="">make: not seen</option>
                {cat.makes.map(m => <option key={m} value={m}>{m}</option>)}
            </select>
            <select className="form-select" value={ctx.model || ''} onChange={e => set('model', e.target.value)}>
                <option value="">model: not seen</option>
                {models.map(([mk, mo]) => <option key={mk + mo} value={mo}>{mo}{ctx.make ? '' : ` (${mk})`}</option>)}
            </select>
            <select className="form-select" value={ctx.type || ''} onChange={e => set('type', e.target.value)}>
                <option value="">type: not seen</option>
                {cat.types.map(t => <option key={t} value={t}>{t}</option>)}
            </select>
        </div>
    );
}

function pbOpenVehicle(plate, onNavigate, toast) {
    fetch(`${window.location.origin}/api/v1/vehicle/${encodeURIComponent(plate)}`)
        .then(r => r.json())
        .then(report => onNavigate('detail', { report }))
        .catch(() => toast && toast('Could not load that vehicle', 'error'));
}

// ------------------------------------------------------------------
// Matching results
// ------------------------------------------------------------------

function PBEvidence({ c }) {
    const ev = c.evidence || {};
    const plate = ev.plate || {};
    const verdictType = v => (v === 'agrees' || v === 'same model') ? 'green'
        : (v === 'differs' || v === 'different vehicle') ? 'red' : (v === 'no evidence' ? 'neutral' : 'orange');
    return (
        <div className="pb-why">
            <div><span className="pb-k">plate</span>
                <span className="mono">{plate.reading}</span> {'→'} <span className="mono">{c.plate}</span>{' '}
                {(plate.ops || []).length ? <span className="pb-ops">{plate.ops.join(' · ')}</span> : <Badge type="green">exact</Badge>}
            </div>
            {ev.colour && <div><span className="pb-k">colour</span><Badge type={verdictType(ev.colour.verdict)}>{ev.colour.verdict}</Badge>
                {ev.colour.seen && <span className="pb-sub"> seen {ev.colour.seen}, registered {ev.colour.registered || '?'}</span>}</div>}
            {ev.model && <div><span className="pb-k">model</span><Badge type={verdictType(ev.model.verdict)}>{ev.model.verdict}</Badge>
                {ev.model.seen && <span className="pb-sub"> seen {ev.model.seen}, registered {ev.model.registered || '?'}</span>}</div>}
            {ev.type && ev.type.verdict !== 'no evidence' && <div><span className="pb-k">type</span>
                <Badge type={verdictType(ev.type.verdict)}>{ev.type.verdict}</Badge></div>}
            <div className="pb-sub">found by: {(c.channels || []).join(', ')}</div>
        </div>
    );
}

function PBMatchResult({ res, onNavigate, toast, onReverse }) {
    const [all, setAll] = React.useState(false);
    if (!res) return null;
    const shown = all ? (res.candidates || []) : (res.candidates || []).slice(0, 5);
    const best = res.candidates && res.candidates[0];
    const bands = res.bands || {};
    let headline;
    if (res.decision === 'AUTO') headline = <>Matched to <span className="mono">{res.best}</span> with probability {pbPct(res.best_probability)} (at least {pbPct(bands.auto, 0)} needed to decide automatically).</>;
    else if (res.decision === 'REVIEW') headline = <>{res.candidates.filter(c => c.probability >= 0.05).length || 1} plausible vehicles; the best, <span className="mono">{best && best.plate}</span>, has {pbPct(res.best_probability)}. A person should choose.</>;
    else headline = <>Probably <b>no registered vehicle</b>: P(none) = {pbPct(res.none_probability)}. An unregistered vehicle or an unreadable plate.</>;
    return (
        <div className="card" style={{ marginTop: 16 }}>
            <div className="card-header">
                <span>Decision &nbsp;<PBDecision d={res.decision} /></span>
                <span className="pb-sub">{(res.candidate_stats || {}).candidates || 0} candidates from {(res.candidate_stats || {}).registry || 0} registered plates
                    &nbsp;(reduction {pbPct((res.candidate_stats || {}).reduction_ratio)})</span>
            </div>
            <div className="card-body">
                <div className={`status-banner ${res.decision === 'AUTO' ? 'status-clear' : 'status-warning'}`} style={{ marginBottom: 14 }}>{headline}</div>
                {(res.hypotheses || []).length > 0 && (
                    <div style={{ marginBottom: 12 }}>
                        <div className="form-section-title">What the plate may say (OCR hypotheses after grammar repair)</div>
                        <div className="pb-chips">
                            {res.hypotheses.slice(0, 6).map(h => (
                                <span key={h.mark} className={`pb-chip ${h.valid ? '' : 'pb-chip-bad'}`} title={(h.passes || []).join(', ')}>
                                    <span className="mono">{h.mark}</span> {pbPct(h.weight, 0)}
                                    {h.valid ? '' : ' · not a valid plate'}
                                    {(h.repairs || []).length ? ` · repaired ${h.repairs.join(', ')}` : ''}
                                </span>))}
                        </div>
                    </div>
                )}
                <table className="data-table">
                    <thead><tr><th>#</th><th>Registered vehicle</th><th style={{ width: 150 }}>Probability</th><th>Why</th><th></th></tr></thead>
                    <tbody>
                        {shown.map(c => (
                            <tr key={c.plate} className={c.plate === res.best ? 'pb-best' : ''}>
                                <td>{c.rank}</td>
                                <td><span className="mono" style={{ fontWeight: 600 }}>{c.plate}</span>
                                    {c.registered && <div className="pb-sub">{[c.registered.colour, c.registered.make, c.registered.model].filter(Boolean).join(' ')}
                                        {c.registered.owner ? ` · ${c.registered.owner}` : ''}{c.sightings ? ` · ${c.sightings} sighting${c.sightings === 1 ? '' : 's'}` : ''}</div>}
                                </td>
                                <td><PBProb p={c.probability} /></td>
                                <td><PBEvidence c={c} /></td>
                                <td style={{ whiteSpace: 'nowrap' }}>
                                    <button className="btn btn-ghost btn-sm" onClick={() => pbOpenVehicle(c.plate, onNavigate, toast)}>View</button>
                                    {onReverse && <button className="btn btn-ghost btn-sm" onClick={() => onReverse(c.plate)}>Reads</button>}
                                </td>
                            </tr>
                        ))}
                        <tr>
                            <td></td>
                            <td><em>None of these</em><div className="pb-sub">an unregistered vehicle, or not a plate</div></td>
                            <td><PBProb p={res.none_probability} /></td>
                            <td></td><td></td>
                        </tr>
                    </tbody>
                </table>
                {(res.candidates || []).length > 5 && (
                    <button className="btn btn-ghost btn-sm" style={{ marginTop: 6 }} onClick={() => setAll(!all)}>
                        {all ? 'Show the top 5' : `Show all ${res.candidates.length} scored vehicles`}</button>)}
                <div className="pb-sub" style={{ marginTop: 8 }}>
                    Probabilities from a conditional logit over the candidates plus "none", calibrated on held-out vehicles.
                    Bands: decide automatically at {pbPct(bands.auto, 0)} or more; abstain when P(none) reaches {pbPct(bands.abstain_if_none, 0)}; review in between.
                </div>
            </div>
        </div>
    );
}

function PBOcrPasses({ ocr }) {
    if (!ocr) return null;
    return (
        <div className="card" style={{ marginTop: 16 }}>
            <div className="card-header"><span>OCR passes</span><span className="pb-sub">{ocr.layout} plate &middot; {ocr.elapsed_ms} ms</span></div>
            <div className="card-body" style={{ padding: 0 }}>
                <table className="data-table">
                    <thead><tr><th>Pass</th><th>Text read</th><th>Normalised</th><th>Confidence</th><th>Grammar</th></tr></thead>
                    <tbody>{(ocr.passes || []).map((p, i) => (
                        <tr key={i}><td className="pb-sub">{p.pass}</td><td className="mono">{p.text || '—'}</td>
                            <td className="mono">{p.normalised || '—'}</td><td>{pbPct(p.confidence, 0)}</td>
                            <td>{p.valid ? <Badge type="green">valid</Badge> : <Badge type="orange">invalid</Badge>}</td></tr>))}
                    </tbody>
                </table>
            </div>
        </div>
    );
}

function PBReverseLookup({ plate, onNavigate, toast, onClose }) {
    const [reads, setReads] = React.useState(null);
    const [records, setRecords] = React.useState(null);
    const box = React.useRef(null);
    React.useEffect(() => {
        if (!plate) return;
        setReads(null); setRecords(null);
        if (box.current && onClose) box.current.scrollIntoView({ behavior: 'smooth', block: 'start' });
        pbApi(`/api/v2/match/vehicle/${encodeURIComponent(plate)}/reads`).then(setReads).catch(e => toast(e.message, 'error'));
        pbApi(`/api/v2/match/vehicle/${encodeURIComponent(plate)}/records`).then(setRecords).catch(() => {});
    }, [plate]);
    if (!plate) return null;
    return (
        <div className="card" style={{ marginTop: 16 }} ref={box}>
            <div className="card-header">
                <span>Everything that may name <span className="mono">{plate}</span></span>
                {onClose && <button className="btn btn-ghost btn-sm" onClick={onClose}>Close</button>}
            </div>
            <div className="card-body">
                {reads === null ? <div className="loading-text"><span className="spinner"></span>Matching every camera read...</div> : (
                    <>
                        {reads.vehicle && <div className="pb-sub" style={{ marginBottom: 10 }}>Registered: {[reads.vehicle.colour, reads.vehicle.make, reads.vehicle.model].filter(Boolean).join(' ')} &middot; {reads.vehicle.owner}</div>}
                        {!reads.registered && <div className="status-banner status-warning" style={{ marginBottom: 10 }}>No register holds {plate}.</div>}
                        <div className="form-section-title">Camera reads recorded under a different string: approximate matches ({reads.approximate.length})</div>
                        {reads.approximate.length === 0 ? <div className="pb-sub">None.</div> : (
                            <table className="data-table"><thead><tr><th>Read</th><th>Image</th><th>Recorded as</th><th>Seen</th><th>Where / when</th><th>P(this vehicle)</th><th>Matcher</th></tr></thead>
                                <tbody>{reads.approximate.map(r => (
                                    <tr key={r.read_id}><td>{r.read_id}</td><td><PBFrame src={r.frame} /></td>
                                        <td className="mono">{r.recorded}<div className="pb-sub">{r.status}</div></td>
                                        <td className="pb-sub">{[r.seen.colour, r.seen.make, r.seen.model].filter(x => x && x !== 'UNKNOWN').join(' ')}</td>
                                        <td className="pb-sub">{r.place}<br />{fmtDateTime(r.time)}</td>
                                        <td><PBProb p={r.probability} /></td><td><PBDecision d={r.decision} /> {r.best && r.best !== plate ? <span className="pb-sub"> best {r.best}</span> : null}</td></tr>))}
                                </tbody></table>)}
                        <div className="form-section-title" style={{ marginTop: 14 }}>Camera reads recorded exactly ({reads.exact.length})</div>
                        {reads.exact.length === 0 ? <div className="pb-sub">None.</div> : (
                            <table className="data-table"><thead><tr><th>Read</th><th>Image</th><th>Recorded as</th><th>Seen</th><th>Where / when</th><th>Status</th></tr></thead>
                                <tbody>{reads.exact.map(r => (
                                    <tr key={r.read_id}><td>{r.read_id}</td><td><PBFrame src={r.frame} /></td><td className="mono">{r.recorded}</td>
                                        <td className="pb-sub">{[r.seen.colour, r.seen.make, r.seen.model].filter(x => x && x !== 'UNKNOWN').join(' ')}</td>
                                        <td className="pb-sub">{r.place}<br />{fmtDateTime(r.time)}</td>
                                        <td>{r.status === 'clone_suspect' ? <Badge type="red">clone suspect</Badge> : <span className="pb-sub">{r.status}</span>}</td></tr>))}
                                </tbody></table>)}
                        <div className="form-section-title" style={{ marginTop: 14 }}>Agency records naming it {records ? `(${records.records.length})` : ''}</div>
                        {records === null ? <div className="pb-sub">loading...</div> : records.records.length === 0 ? <div className="pb-sub">None.</div> : (
                            <table className="data-table"><thead><tr><th>Source</th><th>Record</th><th>Plate as written</th><th>P</th><th>How</th></tr></thead>
                                <tbody>{records.records.map(r => (
                                    <tr key={r.source + r.key}><td>{r.source}</td><td className="mono">{r.key}</td><td className="mono">{r.recorded}</td>
                                        <td><PBProb p={r.probability} /></td><td className="pb-sub">{r.how}</td></tr>))}
                                </tbody></table>)}
                    </>
                )}
            </div>
        </div>
    );
}

// ------------------------------------------------------------------
// Plate Match page (rubric 1)
// ------------------------------------------------------------------

function PlateMatchPage({ onNavigate, toast }) {
    const [mode, setMode] = React.useState('text');
    const [text, setText] = React.useState('');
    const [ctx, setCtx] = React.useState({});
    const [image, setImage] = React.useState(null);
    const [res, setRes] = React.useState(null);
    const [busy, setBusy] = React.useState(false);
    const [reverse, setReverse] = React.useState(null);
    const [reversePlate, setReversePlate] = React.useState('');
    const [readId, setReadId] = React.useState('');
    const catalog = usePBCatalog();

    const run = async () => {
        setBusy(true); setRes(null);
        try {
            const body = Object.assign({ top_n: 100 }, ctx);     // every scored vehicle; the table shows five
            const r = mode === 'text'
                ? await pbApi('/api/v2/match/plate', Object.assign(body, { text }))
                : await pbApi('/api/v2/match/image', Object.assign(body, { image_base64: image }));
            setRes(r);
        } catch (e) { toast(e.message, 'error'); }
        finally { setBusy(false); }
    };
    const pickFile = async e => {
        const f = e.target.files && e.target.files[0];
        if (f) { setImage(await pbFileToDataUrl(f)); setRes(null); }
    };
    const loadFrame = async () => {
        try {
            const r = await pbApi(`/api/v2/camera/read/${encodeURIComponent(readId)}`);
            if (!r.sighting_image) { toast('That read has no stored image', 'error'); return; }
            setImage(await pbUrlToDataUrl(`/${r.sighting_image}`));
            setCtx({ colour: r.colour && r.colour !== 'UNKNOWN' ? r.colour : null, make: r.make && r.make !== 'UNKNOWN' ? r.make : null,
                     model: r.model && r.model !== 'UNKNOWN' ? r.model : null, type: r.vehicle_category && r.vehicle_category !== 'UNKNOWN' ? r.vehicle_category : null });
            setRes(null);
            toast(`Loaded the image of read ${readId} (recorded '${r.vehicle_mark}') and what the camera saw`, 'info');
        } catch (e) { toast(e.message, 'error'); }
    };

    return (
        <div className="page-enter">
            <div className="section-header">
                <h2>Approximate Plate Matching</h2>
                <div className="section-desc">
                    Give a noisy plate, typed or as an image. Every registered vehicle it may be comes back with a calibrated probability
                    and the evidence: the OCR errors that would explain the difference, and whether the colour, make, model and type the
                    camera saw agree. The vehicles are proposed by an index (exact, lookalike, q-gram count filter, TF-IDF) and scored
                    by a conditional logit with a "none of these" option. Use "Reads" on any vehicle for the other direction.
                </div>
            </div>
            <div className="card">
                <div className="card-body">
                    <div className="pb-tabs">
                        <button className={`nav-btn ${mode === 'text' ? 'active' : ''}`} onClick={() => { setMode('text'); setRes(null); }}>Typed plate</button>
                        <button className={`nav-btn ${mode === 'image' ? 'active' : ''}`} onClick={() => { setMode('image'); setRes(null); }}>Scanned image</button>
                    </div>
                    {mode === 'text' ? (
                        <input className="form-input mono" style={{ fontSize: '1.2rem', marginTop: 12 }} placeholder="e.g. DL3CA8I234 or dl 3c ab 1z34"
                               value={text} onChange={e => setText(e.target.value)} onKeyDown={e => e.key === 'Enter' && text && run()} />
                    ) : (
                        <div style={{ marginTop: 12, display: 'flex', gap: 16, alignItems: 'center', flexWrap: 'wrap' }}>
                            <input type="file" accept="image/*" onChange={pickFile} />
                            <span className="pb-sub">or the image of camera read</span>
                            <input className="form-input" style={{ width: 90 }} placeholder="read id" value={readId} onChange={e => setReadId(e.target.value)} />
                            <button className="btn btn-outline btn-sm" onClick={loadFrame} disabled={!readId}>Load</button>
                            {image && <img src={image} alt="query" style={{ maxHeight: 90, borderRadius: 6, border: '1px solid var(--border)' }} />}
                        </div>
                    )}
                    <div className="form-section-title" style={{ marginTop: 14 }}>What else was seen (optional context)</div>
                    <PBContextInputs ctx={ctx} setCtx={setCtx} catalog={catalog} />
                    <div className="form-actions" style={{ marginTop: 12 }}>
                        <button className="btn btn-primary" onClick={run} disabled={busy || (mode === 'text' ? !text : !image)}>
                            {busy ? 'Matching...' : 'Find matching vehicles'}</button>
                        {Object.values(ctx).some(Boolean) && <button className="btn btn-ghost" onClick={() => setCtx({})}>Clear context</button>}
                    </div>
                </div>
            </div>
            {res && res.ocr && <PBOcrPasses ocr={res.ocr} />}
            <PBMatchResult res={res} onNavigate={onNavigate} toast={toast} onReverse={p => setReverse(p)} />

            <div className="card" style={{ marginTop: 16 }}>
                <div className="card-header">Vice versa: from a vehicle to every read and record that may name it</div>
                <div className="card-body" style={{ display: 'flex', gap: 10 }}>
                    <input className="form-input mono" placeholder="registered plate, e.g. DL3CAB1234" value={reversePlate}
                           onChange={e => setReversePlate(e.target.value)} onKeyDown={e => e.key === 'Enter' && reversePlate && setReverse(reversePlate)} />
                    <button className="btn btn-outline" onClick={() => setReverse(reversePlate)} disabled={!reversePlate}>Find reads</button>
                </div>
            </div>
            {reverse && <PBReverseLookup plate={reverse} onNavigate={onNavigate} toast={toast} onClose={() => setReverse(null)} />}
        </div>
    );
}

// ------------------------------------------------------------------
// Data Quality page (rubric 2)
// ------------------------------------------------------------------

function PBChanges({ changes }) {
    if (!changes || !changes.length) return null;
    return (
        <div className="pb-changes">
            {changes.map((c, i) => (
                <div key={i}><span className="pb-k">{c.attribute || c.column}</span>
                    <span className="mono pb-old">{c.old === null || c.old === undefined ? '(empty)' : String(c.old)}</span> {'→'}{' '}
                    <span className="mono pb-new">{c.new === null || c.new === undefined ? '(empty)' : String(c.new)}</span></div>
            ))}
        </div>
    );
}

function PBIssueEvidence({ ev }) {
    const c = (ev.candidates || [])[0];
    if (!c || !c.evidence) return null;
    const e = c.evidence;
    return (
        <div className="pb-sub" style={{ marginTop: 4 }}>
            best match <span className="mono">{c.plate}</span>{' · '}
            plate {(e.plate && e.plate.ops && e.plate.ops.length) ? e.plate.ops.slice(0, 3).join(', ') : 'exact'}
            {e.colour && e.colour.verdict !== 'no evidence' ? ` · colour ${e.colour.verdict}` : ''}
            {e.model && e.model.verdict !== 'no evidence' ? ` · model: ${e.model.verdict}` : ''}
            {ev.none_probability !== undefined ? ` · P(none) ${pbPct(ev.none_probability)}` : ''}
        </div>
    );
}

function PBIssue({ issue, onApply, onChoose, busy }) {
    const ev = issue.evidence || {};
    const firstChoice = (issue.options || []).find(o => o.id === issue.recommended) || (issue.options || []).find(o => o.id !== 'keep');
    return (
        <div className={`pb-issue pb-issue-${issue.decision.toLowerCase()}`}>
            <div className="pb-issue-head">
                <Badge type={issue.severity === 'finding' ? 'neutral' : 'accent'}>{issue.code}</Badge>
                <span className="pb-issue-title">{issue.title}</span>
                <span className="pb-sub">{issue.source} &middot; <span className="mono">{String(issue.key)}</span></span>
                <span style={{ flex: 1 }}></span>
                {issue.probability !== null && issue.probability !== undefined && <span className="pb-sub">P = {pbPct(issue.probability)}</span>}
                <PBDecision d={issue.decision} />
            </div>
            <div className="pb-issue-body">
                {ev.frame && <PBFrame src={ev.frame} height={44} />}
                <div style={{ flex: 1 }}>
                    <div className="pb-expl">{issue.explanation}</div>
                    {issue.source === 'camera' && issue.decision === 'REVIEW' && <PBIssueEvidence ev={ev} />}
                    <PBChanges changes={issue.changes} />
                    {issue.op === 'delete' && <div className="pb-changes"><span className="pb-k">action</span> delete this record</div>}
                    {issue.decision === 'REVIEW' && (
                        <div className="pb-options">
                            {(issue.options || []).map(o => (
                                <button key={o.id} disabled={busy}
                                        className={`btn btn-sm ${o === firstChoice ? 'btn-primary' : (o.id === 'keep' ? 'btn-ghost' : 'btn-outline')}`}
                                        title={o.probability !== undefined && o.probability !== null ? `P = ${pbPct(o.probability)}` : ''}
                                        onClick={() => onChoose(issue.id, o.id)}>{o.label}{o.probability ? ` (${pbPct(o.probability, 0)})` : ''}</button>))}
                        </div>)}
                </div>
                <div className="pb-actions">
                    {issue.decision === 'AUTO' && (issue.changes.length > 0 || issue.op === 'delete') &&
                        <button className="btn btn-success btn-sm" disabled={busy} onClick={() => onApply(issue.id)}>Apply</button>}
                    {issue.decision === 'FINDING' && <button className="btn btn-ghost btn-sm" disabled={busy} onClick={() => onChoose(issue.id, 'keep')}>Acknowledge</button>}
                </div>
            </div>
        </div>
    );
}

function DataQualityPage({ onNavigate, toast }) {
    const [scan, setScan] = React.useState(null);
    const [busy, setBusy] = React.useState(false);
    const [tab, setTab] = React.useState('issues');
    const [log, setLog] = React.useState(null);
    const [filter, setFilter] = React.useState({ code: '', source: '', decision: '', q: '' });
    const [shown, setShown] = React.useState(60);

    const load = async () => {
        setBusy(true);
        try { setScan(await pbApi('/api/v2/quality/scan')); }
        catch (e) { toast(e.message, 'error'); }
        finally { setBusy(false); }
    };
    const loadLog = async () => {
        try { setLog(await pbApi('/api/v2/quality/log?limit=300')); } catch (e) { toast(e.message, 'error'); }
    };
    React.useEffect(() => { load(); }, []);
    React.useEffect(() => { if (tab === 'log') loadLog(); }, [tab]);

    const after = (r, verb) => {
        if (r.failed && r.failed.length) toast(`${r.applied} applied, ${r.failed.length} failed: ${r.failed[0].error}`, 'error');
        else if (r.ok === false) toast(r.error || 'Failed', 'error');
        else toast(verb, 'success');
    };
    const applyAll = async () => {
        setBusy(true);
        try { const r = await pbApi('/api/v2/quality/apply', { ids: null }); after(r, `${r.applied} automatic fixes applied`); await load(); }
        catch (e) { toast(e.message, 'error'); setBusy(false); }
    };
    const applyOne = async id => {
        setBusy(true);
        try { const r = await pbApi('/api/v2/quality/apply', { ids: [id] }); after(r, 'Applied'); await load(); }
        catch (e) { toast(e.message, 'error'); setBusy(false); }
    };
    const choose = async (id, option) => {
        setBusy(true);
        try { const r = await pbApi(`/api/v2/quality/review/${id}`, { option }); after(r, 'Decision recorded'); await load(); }
        catch (e) { toast(e.message, 'error'); setBusy(false); }
    };
    const [confirmBulk, setConfirmBulk] = React.useState(false);
    const acceptTop = async () => {
        setConfirmBulk(false); setBusy(true);
        const reviews = (scan ? scan.issues : []).filter(i => i.decision === 'REVIEW');
        let ok = 0, failed = 0;
        for (const i of reviews) {
            const choice = i.recommended || 'keep';
            try { const r = await pbApi(`/api/v2/quality/review/${i.id}`, { option: choice, note: 'accepted the highlighted (recommended) option in bulk' }); r.ok === false ? failed++ : ok++; }
            catch (e) { failed++; }
        }
        toast(`${ok} reviews accepted${failed ? `, ${failed} failed` : ''}`, failed ? 'error' : 'success');
        await load();
    };
    const undo = async cid => {
        try { const r = await pbApi(`/api/v2/quality/undo/${cid}`, {}); after(r, `Change ${cid} undone`); loadLog(); load(); }
        catch (e) { toast(e.message, 'error'); }
    };

    const s = scan && scan.summary;
    const issues = scan ? scan.issues.filter(i =>
        (!filter.code || i.code === filter.code) && (!filter.source || i.source === filter.source) &&
        (!filter.decision || i.decision === filter.decision) &&
        (!filter.q || (String(i.key) + ' ' + i.explanation).toUpperCase().includes(filter.q.toUpperCase()))) : [];
    const order = { REVIEW: 0, AUTO: 1, FINDING: 2 };
    issues.sort((a, b) => (order[a.decision] - order[b.decision]) || a.code.localeCompare(b.code));

    return (
        <div className="page-enter">
            <div className="section-header">
                <h2>Data Quality: cleansing under uncertainty</h2>
                <div className="section-desc">
                    Every record is checked against the image evidence stored with each camera read (four OCR passes) and the context
                    around it: what the camera saw, the register's particulars, owner names, chassis numbers and journey times.
                    Decisive repairs are automatic; uncertain ones wait for a person; every change is logged and can be undone. Insert,
                    delete or modify a record anywhere and scan again: only what changed is re-examined.
                </div>
            </div>
            {scan && Object.keys(scan.unavailable || {}).length > 0 && (
                <div className="status-banner status-warning" style={{ marginBottom: 14 }}>
                    Not reachable now: {Object.keys(scan.unavailable).join(', ')}.{' '}
                    {Object.keys((s && s.withheld) || {}).length
                        ? `Not checked until it answers: ${Object.entries(s.withheld).map(([k, v]) => v).join('; ')}. Nothing is proposed from stale data.`
                        : 'Scan again once the node answers.'}
                </div>)}
            <div className="stats-row" style={{ marginBottom: 16 }}>
                <div className={`stat-card ${s && s.open_anomalies ? 'orange' : 'green'}`}><div className="stat-value">{s ? s.open_anomalies : '…'}</div><div className="stat-label">Open anomalies</div></div>
                <div className="stat-card green"><div className="stat-value">{s ? s.auto_fixable : '…'}</div><div className="stat-label">Fixable automatically</div></div>
                <div className="stat-card accent"><div className="stat-value">{s ? s.needs_review : '…'}</div><div className="stat-label">Need a person</div></div>
                <div className="stat-card muted"><div className="stat-value">{s ? s.open_findings : '…'}</div><div className="stat-label">Findings (not errors)</div></div>
            </div>
            <div className="filter-bar" style={{ display: 'flex', gap: 10, flexWrap: 'wrap', alignItems: 'center', marginBottom: 14 }}>
                <button className="btn btn-primary" onClick={load} disabled={busy}>{busy ? 'Working...' : 'Scan again'}</button>
                <button className="btn btn-success" onClick={applyAll} disabled={busy || !s || !s.auto_fixable}>Apply all {s ? s.auto_fixable : ''} automatic fixes</button>
                <button className="btn btn-outline" onClick={() => setConfirmBulk(true)} disabled={busy || !s || !s.needs_review}
                        title="After looking through the review cards: take the highlighted suggestion on each">Accept every highlighted suggestion ({s ? s.needs_review : 0})</button>
                <span style={{ flex: 1 }}></span>
                <button className={`nav-btn ${tab === 'issues' ? 'active' : ''}`} onClick={() => setTab('issues')}>Issues</button>
                <button className={`nav-btn ${tab === 'log' ? 'active' : ''}`} onClick={() => setTab('log')}>Audit log</button>
            </div>
            {scan && <div className="pb-sub" style={{ marginBottom: 10 }}>
                Scanned {scan.scanned_at} in {scan.seconds}s &middot; records: {Object.entries(scan.records).map(([k, v]) => `${k} ${v}`).join(', ')}
                {scan.resolution_cache ? ` · camera reads re-resolved: ${scan.resolution_cache.resolved || 0}, from cache: ${scan.resolution_cache.cached || 0}` : ''}
            </div>}

            {tab === 'issues' && scan && (
                <>
                    <div className="pb-chips" style={{ marginBottom: 10 }}>
                        {Object.entries(s.by_code || {}).sort().map(([code, n]) => (
                            <span key={code} className={`pb-chip pb-click ${filter.code === code ? 'pb-chip-on' : ''}`}
                                  onClick={() => setFilter(Object.assign({}, filter, { code: filter.code === code ? '' : code }))}>
                                <b>{code}</b> {PB_CODES[code]} &middot; {n}</span>))}
                    </div>
                    <div style={{ display: 'flex', gap: 10, marginBottom: 12, flexWrap: 'wrap' }}>
                        <select className="form-select" style={{ width: 160 }} value={filter.source} onChange={e => setFilter(Object.assign({}, filter, { source: e.target.value }))}>
                            <option value="">all sources</option>{['camera', 'rto', 'insurance', 'police'].map(x => <option key={x}>{x}</option>)}</select>
                        <select className="form-select" style={{ width: 160 }} value={filter.decision} onChange={e => setFilter(Object.assign({}, filter, { decision: e.target.value }))}>
                            <option value="">all decisions</option>{['REVIEW', 'AUTO', 'FINDING'].map(x => <option key={x}>{x}</option>)}</select>
                        <input className="form-input" style={{ maxWidth: 280 }} placeholder="search key or text" value={filter.q} onChange={e => setFilter(Object.assign({}, filter, { q: e.target.value }))} />
                        <span className="pb-sub" style={{ alignSelf: 'center' }}>{issues.length} shown</span>
                    </div>
                    {issues.length === 0 ? <div className="empty-state">No open issues{filter.code || filter.source || filter.decision || filter.q ? ' match the filter' : ': the recorded data is clean'}.</div> :
                        issues.slice(0, shown).map(i => <PBIssue key={i.id} issue={i} busy={busy} onApply={applyOne} onChoose={choose} />)}
                    {issues.length > shown && <button className="btn btn-ghost" onClick={() => setShown(shown + 100)}>Show more ({issues.length - shown} left)</button>}
                </>
            )}
            {confirmBulk && (
                <div className="modal-overlay" onClick={() => setConfirmBulk(false)}>
                    <div className="modal" onClick={e => e.stopPropagation()}>
                        <h3>Accept {s.needs_review} suggestions?</h3>
                        <p>Each review card's highlighted option is recorded as a person's decision: the most probable vehicle where the options carry probabilities, otherwise the option that changes least.
                           Only do this after reading the cards; anything can be undone from the audit log.</p>
                        <div className="modal-actions">
                            <button className="btn btn-outline" onClick={() => setConfirmBulk(false)}>Cancel</button>
                            <button className="btn btn-primary" onClick={acceptTop}>Accept</button>
                        </div>
                    </div>
                </div>)}
            {tab === 'log' && (
                log === null ? <div className="loading-text"><span className="spinner"></span>Loading...</div> : (
                    <div className="card"><div className="card-body" style={{ padding: 0 }}>
                        <div className="pb-sub" style={{ padding: '10px 14px' }}>{log.counts.changes} changes recorded, {log.counts.in_force} in force ({log.counts.automatic_in_force} automatic). Stored in cleansing.db.</div>
                        <table className="data-table"><thead><tr><th>#</th><th>When</th><th>Anomaly</th><th>Record</th><th>Change</th><th>By</th><th></th></tr></thead>
                            <tbody>{log.changes.map(c => (
                                <tr key={c.change_id} style={c.undone_at ? { opacity: 0.45 } : {}}>
                                    <td>{c.change_id}</td><td className="pb-sub">{fmtDateTime(c.applied_at)}</td>
                                    <td><Badge type="accent">{c.code}</Badge></td>
                                    <td className="pb-sub">{c.source} <span className="mono">{String(c.key)}</span></td>
                                    <td>{c.op === 'delete' ? <span className="pb-sub">deleted the record</span> : <PBChanges changes={c.changes} />}
                                        <div className="pb-sub" style={{ maxWidth: 520 }}>{c.explanation}</div></td>
                                    <td>{c.decided_by}</td>
                                    <td>{c.undone_at ? <span className="pb-sub">undone</span> : <button className="btn btn-ghost btn-sm" onClick={() => undo(c.change_id)}>Undo</button>}</td>
                                </tr>))}</tbody></table>
                    </div></div>)
            )}
        </div>
    );
}

// ------------------------------------------------------------------
// Camera Reads page (live insert / modify / delete)
// ------------------------------------------------------------------

function CameraReadsPage({ onNavigate, toast }) {
    const [reads, setReads] = React.useState(null);
    const [q, setQ] = React.useState('');
    const [mode, setMode] = React.useState('text');
    const [form, setForm] = React.useState({ text: '', place: '' });
    const [ctx, setCtx] = React.useState({});
    const [image, setImage] = React.useState(null);
    const [busy, setBusy] = React.useState(false);
    const [editing, setEditing] = React.useState(null);
    const [confirm, setConfirm] = React.useState(null);
    const catalog = usePBCatalog();

    const load = () => pbApi(`/api/v2/camera/reads?limit=80&q=${encodeURIComponent(q)}`).then(r => setReads(r.reads)).catch(e => toast(e.message, 'error'));
    React.useEffect(() => { load(); }, []);

    const insert = async () => {
        setBusy(true);
        try {
            const body = Object.assign({ place: form.place || null }, ctx, mode === 'text' ? { text: form.text } : { image_base64: image });
            const r = await pbApi('/api/v2/camera/read', body);
            toast(`Read ${r.read_id} inserted, recorded as '${r.recorded}'. Open Data Quality to see what cleansing makes of it.`, 'success');
            setForm({ text: '', place: form.place }); setImage(null); load();
        } catch (e) { toast(e.message, 'error'); }
        finally { setBusy(false); }
    };
    const save = async () => {
        const fields = {};
        ['vehicle_mark', 'colour', 'make', 'model', 'vehicle_category', 'sighting_place'].forEach(k => {
            if (editing[k] !== editing._orig[k]) fields[k] = editing[k];
        });
        try { const r = await pbApi(`/api/v2/camera/read/${editing.sighting_id}`, fields, 'PUT');
              toast(r.ok ? `Read ${editing.sighting_id} modified (${r.changed} field(s))` : (r.error || 'not changed'), r.ok ? 'success' : 'error');
              setEditing(null); load(); }
        catch (e) { toast(e.message, 'error'); }
    };
    const remove = async id => {
        try { const r = await pbApi(`/api/v2/camera/read/${id}`, undefined, 'DELETE'); toast(r.ok ? `Read ${id} deleted` : 'Not deleted', r.ok ? 'success' : 'error'); load(); }
        catch (e) { toast(e.message, 'error'); }
        setConfirm(null);
    };

    return (
        <div className="page-enter">
            <div className="section-header">
                <h2>Camera Reads</h2>
                <div className="section-desc">The roadside ANPR source, held on this machine. Insert a read (an image runs through the OCR; text is stored
                    as the camera recorded it), modify one, or delete one. The matcher and the cleansing engine notice on their next query.</div>
            </div>
            <div className="card">
                <div className="card-header">Insert a sighting</div>
                <div className="card-body">
                    <div className="pb-tabs">
                        <button className={`nav-btn ${mode === 'text' ? 'active' : ''}`} onClick={() => setMode('text')}>Recorded text</button>
                        <button className={`nav-btn ${mode === 'image' ? 'active' : ''}`} onClick={() => setMode('image')}>Image</button>
                    </div>
                    <div style={{ display: 'flex', gap: 10, marginTop: 12, flexWrap: 'wrap', alignItems: 'center' }}>
                        {mode === 'text'
                            ? <input className="form-input mono" style={{ maxWidth: 260 }} placeholder="plate as read, e.g. DL3CA8I234" value={form.text} onChange={e => setForm(Object.assign({}, form, { text: e.target.value }))} />
                            : <><input type="file" accept="image/*" onChange={async e => { const f = e.target.files[0]; if (f) setImage(await pbFileToDataUrl(f)); }} />
                                {image && <img src={image} alt="new read" style={{ maxHeight: 60 }} />}</>}
                        <select className="form-select" style={{ maxWidth: 260 }} value={form.place} onChange={e => setForm(Object.assign({}, form, { place: e.target.value }))}>
                            <option value="">gantry: Manual entry</option>
                            {(catalog ? catalog.gantries : []).map(g => <option key={g}>{g}</option>)}
                        </select>
                    </div>
                    <div className="form-section-title" style={{ marginTop: 12 }}>What the camera saw</div>
                    <PBContextInputs ctx={ctx} setCtx={setCtx} catalog={catalog} />
                    <div className="form-actions" style={{ marginTop: 12 }}>
                        <button className="btn btn-primary" disabled={busy || (mode === 'text' ? !form.text : !image)} onClick={insert}>{busy ? 'Inserting...' : 'Insert read'}</button>
                        <button className="btn btn-ghost" onClick={() => onNavigate('quality')}>Open Data Quality</button>
                    </div>
                </div>
            </div>
            <div className="card" style={{ marginTop: 16 }}>
                <div className="card-header">
                    <span>Recent reads</span>
                    <span style={{ display: 'flex', gap: 8 }}>
                        <input className="form-input" style={{ width: 220 }} placeholder="filter by plate" value={q} onChange={e => setQ(e.target.value)} onKeyDown={e => e.key === 'Enter' && load()} />
                        <button className="btn btn-ghost btn-sm" onClick={load}>Filter</button>
                    </span>
                </div>
                <div className="card-body" style={{ padding: 0, maxHeight: 560, overflowY: 'auto' }}>
                    {reads === null ? <div className="loading-text"><span className="spinner"></span>Loading...</div> : (
                        <table className="data-table"><thead><tr><th>Read</th><th>Image</th><th>Recorded</th><th>Raw OCR</th><th>Seen</th><th>Where / when</th><th>Status</th><th></th></tr></thead>
                            <tbody>{reads.map(r => (
                                <tr key={r.sighting_id}>
                                    <td>{r.sighting_id}</td><td><PBFrame src={r.sighting_image} /></td>
                                    <td className="mono">{r.vehicle_mark}</td><td className="mono pb-sub">{r.raw_ocr_text}</td>
                                    <td className="pb-sub">{[r.colour, r.make, r.model].filter(x => x && x !== 'UNKNOWN').join(' ')}</td>
                                    <td className="pb-sub">{r.sighting_place}<br />{fmtDateTime(r.sighting_time)}</td>
                                    <td className="pb-sub">{r.quality_status}</td>
                                    <td style={{ whiteSpace: 'nowrap' }}>
                                        <button className="btn btn-ghost btn-sm" onClick={() => setEditing(Object.assign({ _orig: r }, r))}>Edit</button>
                                        <button className="btn btn-ghost btn-sm" onClick={() => setConfirm(r.sighting_id)}>Delete</button>
                                    </td>
                                </tr>))}</tbody></table>)}
                </div>
            </div>
            {editing && (
                <div className="modal-overlay" onClick={() => setEditing(null)}>
                    <div className="modal" onClick={e => e.stopPropagation()} style={{ minWidth: 460 }}>
                        <h3>Modify read {editing.sighting_id}</h3>
                        {['vehicle_mark', 'colour', 'make', 'model', 'vehicle_category', 'sighting_place'].map(k => (
                            <div key={k} className="form-group" style={{ marginBottom: 8 }}>
                                <label className="form-label">{k}</label>
                                <input className="form-input mono" value={editing[k] || ''} onChange={e => setEditing(Object.assign({}, editing, { [k]: e.target.value }))} />
                            </div>))}
                        <div className="modal-actions">
                            <button className="btn btn-outline" onClick={() => setEditing(null)}>Cancel</button>
                            <button className="btn btn-primary" onClick={save}>Save</button>
                        </div>
                    </div>
                </div>)}
            {confirm && <ConfirmModal title={`Delete read ${confirm}?`} message="The read is removed from the camera source. The audit log keeps nothing of it: this is a real delete."
                                      onConfirm={() => remove(confirm)} onCancel={() => setConfirm(null)} />}
        </div>
    );
}

// ------------------------------------------------------------------
// Algorithm page: the evidence for the choice (rubric 1 justification)
// ------------------------------------------------------------------

function AlgorithmPage() {
    const [ev, setEv] = React.useState(null);
    React.useEffect(() => { pbApi('/api/v2/eval').then(setEv).catch(() => setEv({})); }, []);
    if (ev === null) return <div className="loading-text"><span className="spinner"></span>Loading the evaluation...</div>;
    const m = ev.matcher;
    if (!m) return <div className="empty-state">No evaluation yet. In the mediator folder run <span className="mono">python -m matching.train</span>.</div>;
    const combos = m.combinations || {};
    const fin = combos.f || {};
    const st = m.stress || {};
    const occ = (st.occluded_twin || {}).models || {};
    const bake = Object.entries(m.measure_bakeoff || {}).sort((a, b) => ((b[1].misread || {}).top1 || 0) - ((a[1].misread || {}).top1 || 0));
    const lecture = bake.filter(([n]) => n !== 'Learned noisy channel');
    const cg = (m.candidate_generation || {}).multi_pass || {};
    const pr = m.protocol || {};
    const fm = m.final_model || {};
    const c = ev.cleansing;
    const vs = s => s.versus_final ? `${s.versus_final.mean >= 0 ? '+' : ''}${s.versus_final.mean.toFixed(3)} [${s.versus_final.lo.toFixed(3)}, ${s.versus_final.hi.toFixed(3)}]` : '—';
    const kinds = (m.data || {}).by_kind || {};
    return (
        <div className="page-enter">
            <div className="section-header">
                <h2>Why this algorithm</h2>
                <div className="section-desc">Every number here comes from <span className="mono">python -m matching.train</span> and <span className="mono">python -m cleansing.evaluate</span>.
                    {pr.folds ? <> {m.data.captures} labelled captures, {pr.folds}-fold cross-validation split by vehicle (lecture p83): each capture is scored once, by models that never saw its vehicle.</> : ' Split by vehicle (lecture p83).'} Generated {m.built}.</div>
            </div>
            <div className="card"><div className="card-header">The pipeline (lecture p68: candidates, features, score, decide)</div>
                <div className="card-body pb-text">
                    <ol>
                        <li><b>Read</b>: four OCR passes over the plate image (original, upscaled, sharpened, binarised); the Indian plate grammar repairs letter/digit slots.</li>
                        <li><b>Candidates</b> (filter, lecture p45-53, p80): exact &cup; lookalike key &cup; bigram count filter with size filter (ED &le; 3) &cup; TF-IDF top-20.
                            Pair completeness <b>{pbPct(cg.pair_completeness, 2)}</b> with {cg.avg_candidates} candidates per read: <b>{pbPct(cg.reduction_ratio)}</b> of comparisons avoided.</li>
                        <li><b>Features</b>: a <b>noisy-channel</b> edit distance whose costs are learned from this OCR's own errors (Needleman-Wunsch with a learned substitution matrix),
                            Levenshtein, TF-IDF cosine, bigram Jaccard, exact and lookalike flags; and <b>context</b>: colour (learned confusion model), make/model and body type (learned likelihood ratios).</li>
                        <li><b>Score</b>: a conditional logit over the candidates <i>plus "none of these"</i>, regularised and temperature-calibrated on validation (ECE {fin.ece}).</li>
                        <li><b>Decide</b> (p81): automatic above {pbPct((fm.bands || {}).tau_auto, 1)}, abstain when P(none) &ge; {pbPct((fm.bands || {}).tau_none, 1)},
                            review between; thresholds chosen by expected cost (wrong automatic attribution {(m.costs || {}).wrong_auto}, review {(m.costs || {}).review}, missed vehicle {(m.costs || {}).missed}).</li>
                    </ol>
                    <p><b>Why not one string measure?</b> Ranking the whole register, the best lecture measure ({lecture.length ? lecture[0][0] : '—'}) puts the true vehicle first for {lecture.length ? pbPct((lecture[0][1].misread || {}).top1) : '—'} of misread plates,
                        but no similarity score is a probability, so it cannot say when to stop and abstain. And when the one character that separates two registered near-twins is unreadable, the plate alone is a coin flip:
                        string features only, top-1 <b>{pbPct((occ.d || {}).top1)}</b>; with colour, make and model, <b>{pbPct((occ.f || {}).top1)}</b> with {(occ.f || {}).wrong_auto} wrong automatic attributions.
                        Context is what cleanses a noisy plate, as the problem statement asks.</p>
                </div></div>

            <div className="card" style={{ marginTop: 16 }}><div className="card-header">1. Each lecture measure alone, ranking all {m.data.registry} registered plates ({(bake[0] && bake[0][1].misread && bake[0][1].misread.n) || ''} misread captures)</div>
                <div className="card-body" style={{ padding: 0 }}><table className="data-table">
                    <thead><tr><th>Measure</th><th>Top-1 misread</th><th>Top-5 misread</th><th>MRR misread</th><th>Top-1 misread near-twins</th><th>Top-1 correctly read</th></tr></thead>
                    <tbody>{bake.map(([name, s]) => (<tr key={name}><td>{name}</td><td>{pbPct((s.misread || {}).top1)}</td>
                        <td>{pbPct((s.misread || {}).top5)}</td><td>{((s.misread || {}).mrr || 0).toFixed(3)}</td><td>{pbPct((s.twin_misread || {}).top1)}</td><td>{pbPct((s.correct_sample || {}).top1)}</td></tr>))}</tbody>
                </table></div></div>

            <div className="card" style={{ marginTop: 16 }}><div className="card-header">2. Ways of combining the evidence (the same {fin.n} test reads: {fin.n_unregistered} produced by no registered vehicle)</div>
                <div className="card-body" style={{ padding: 0 }}><table className="data-table">
                    <thead><tr><th></th><th>Approach</th><th>Top-1</th><th>Misread</th><th>Twins</th><th>Unregistered not attributed</th><th>Fleet neighbours not attributed</th><th>Auto</th><th>Review</th><th>Wrong autos</th><th>Cost/read (sd)</th><th>Cost vs final, 95%</th><th>ECE</th></tr></thead>
                    <tbody>{Object.entries(combos).map(([k, s]) => (<tr key={k} className={k === 'f' ? 'pb-best' : ''}><td>{k}</td><td>{s.name}</td>
                        <td>{pbPct(s.top1_registered)}</td><td>{pbPct(s.top1_misread)}</td><td>{pbPct(s.top1_twin)}</td><td>{pbPct(s.unregistered_not_attributed)}</td>
                        <td>{pbPct((s.not_attributed_by_kind || {}).fleet_neighbour)}</td>
                        <td>{pbPct(s.auto_share)}</td><td>{pbPct(s.review_share)}</td><td>{s.wrong_auto}</td>
                        <td>{s.expected_cost_per_read}{s.cost_sd !== undefined ? ` (${s.cost_sd})` : ''}</td><td className="mono">{vs(s)}</td><td>{s.ece === null ? '—' : s.ece}</td></tr>))}</tbody>
                </table>
                    <div className="pb-sub" style={{ padding: '10px 14px' }}>Cost per read: wrong automatic attribution {(m.costs || {}).wrong_auto}, review {(m.costs || {}).review}, missed vehicle {(m.costs || {}).missed}.
                        "Cost vs final" is the approach's cost minus the final model's on the same reads; the interval resamples vehicles 2000 times, so an interval above zero means the final model is cheaper beyond chance.
                        {Object.keys(kinds).length ? ` Unregistered captures: ${Object.entries(kinds).filter(([k]) => k !== 'registered').map(([k, v]) => `${k.replace(/_/g, ' ')} ${v}`).join(', ')}.` : ''}</div>
                </div></div>

            <div className="card" style={{ marginTop: 16 }}><div className="card-header">3. Stress tests: where the plate alone cannot decide</div>
                <div className="card-body" style={{ padding: 0 }}>{Object.entries(st).map(([k, v]) => (
                    <div key={k}><div className="pb-sub" style={{ padding: '10px 14px' }}><b>{v.what}</b> ({v.cases} reads)</div>
                        <table className="data-table"><thead><tr><th></th><th>Approach</th><th>Top-1 (ties count as wrong)</th><th>Wrong automatic attributions</th><th>Sent to review</th></tr></thead>
                            <tbody>{Object.entries(v.models).map(([mk, r]) => (<tr key={mk} className={mk === 'f' ? 'pb-best' : ''}><td>{mk}</td><td>{(combos[mk] || {}).name || mk}</td>
                                <td>{pbPct(r.top1)}</td><td>{r.wrong_auto}</td><td>{pbPct(r.review_share)}</td></tr>))}</tbody></table></div>))}
                </div></div>

            <div className="card" style={{ marginTop: 16 }}><div className="card-header">4. The deployed model's weights and decision policy</div>
                <div className="card-body" style={{ display: 'flex', gap: 24, flexWrap: 'wrap' }}>
                    <table className="info-table" style={{ maxWidth: 360 }}><tbody>{(fm.weights || []).map(w => (
                        <tr key={w.feature}><td className="mono">{w.feature}</td><td className="mono">{w.weight > 0 ? '+' : ''}{w.weight.toFixed(3)}</td></tr>))}</tbody></table>
                    <div style={{ flex: 1, minWidth: 360 }}>
                        <table className="data-table"><thead><tr><th>Policy</th><th>&tau; auto</th><th>&tau; none</th><th>Auto</th><th>Review</th><th>Abstain</th><th>Wrong autos</th><th>Cost/read</th></tr></thead>
                            <tbody>{Object.entries(fm.policies || {}).map(([k, p]) => (<tr key={k}><td>{k}</td><td>{p.tau_auto}</td><td>{p.tau_none}</td>
                                <td>{pbPct(p.auto_share)}</td><td>{pbPct(p.review_share)}</td><td>{pbPct(p.abstain_share)}</td><td>{p.wrong_auto}</td><td>{p.expected_cost_per_read}</td></tr>))}</tbody></table>
                        <div className="pb-sub" style={{ marginTop: 8 }}>{pr.deployed ? `Fitted on ${pr.deployed.train} captures, validated on ${pr.deployed.validation}. ` : ''}
                            {fm.l2 !== undefined ? `L2 ${fm.l2} chosen on validation likelihood; ` : ''}temperature {fm.temperature && fm.temperature.toFixed(2)}. The OCR's most frequent confusions, learned:
                            {' '}{(m.noisy_channel.top_confusions || []).slice(0, 8).map(x => `${x.true}→${x.read_as} ${pbPct(x.p)}`).join(', ')}</div>
                        <div className="pb-sub" style={{ marginTop: 6 }}>Levenshtein, TF-IDF cosine and bigram Jaccard measure nearly the same thing, so their weights offset each other
                            (one can be negative); only their combined effect means anything. What each group adds is measured by the ablations in table 2 (b, d, e, f).</div>
                    </div>
                </div>
                {(fin.wrong_autos || []).length > 0 && (
                    <div style={{ padding: '0 14px 14px' }}>
                        <div className="pb-sub" style={{ marginBottom: 6 }}><b>Every wrong automatic attribution of the final model</b> ({fin.wrong_autos.length} of {fin.n} test reads), and why it happened:</div>
                        <table className="data-table"><thead><tr><th>Capture</th><th>Kind</th><th>True plate</th><th>OCR passes</th><th>Camera saw</th><th>Attributed to</th><th>P</th></tr></thead>
                            <tbody>{fin.wrong_autos.map(w => (<tr key={w.capture}><td>{w.capture}</td><td>{w.kind.replace(/_/g, ' ')}</td><td className="mono">{w.true_plate}</td>
                                <td className="mono">{w.passes.join(' · ')}</td><td>{w.seen.filter(x => x && x !== 'UNKNOWN').join(' ')}</td><td className="mono">{w.attributed_to}</td><td>{w.p}</td></tr>))}</tbody></table>
                    </div>)}
            </div>

            <div className="card" style={{ marginTop: 16 }}><div className="card-header">5. Agency records with a mistyped plate (record repair)</div>
                <div className="card-body" style={{ padding: 0 }}><table className="data-table"><thead><tr><th>Records</th><th>Count</th><th>Fixed correctly</th><th>Fixed wrongly</th><th>Review</th><th>Left alone</th></tr></thead>
                    <tbody>{Object.entries((m.record_repair || {}).real_injected_errors || {}).map(([k, v]) => (<tr key={k}><td>{k}</td><td>{v.records}</td><td>{v.auto_correct || 0}</td>
                        <td>{v.auto_wrong || 0}</td><td>{(v.review_truth_first || 0) + (v.review || 0)}</td><td>{(v.left_alone || 0) + (v.abstained || 0)}</td></tr>))}</tbody></table></div></div>

            {c && <div className="card" style={{ marginTop: 16 }}><div className="card-header">6. Cleansing against the injected anomalies (on a copy of the data)</div>
                <div className="card-body" style={{ padding: 0 }}><table className="data-table"><thead><tr><th>Anomaly</th><th>Records</th><th>Fixed correctly</th><th>Fixed wrongly</th><th>Review</th><th>Missed</th><th>Other</th></tr></thead>
                    <tbody>{Object.entries(c.detection || {}).sort().map(([k, v]) => {
                        const other = Object.entries(v).filter(([kk]) => !['records', 'auto_correct', 'auto_wrong', 'review', 'review_truth_offered', 'missed'].includes(kk));
                        return (<tr key={k}><td>{k}</td><td>{v.records || ''}</td><td>{v.auto_correct || 0}</td><td>{v.auto_wrong || 0}</td>
                            <td>{(v.review || 0) + (v.review_truth_offered || 0)}</td><td>{v.missed || 0}</td><td className="pb-sub">{other.map(([kk, vv]) => `${kk.replace(/_/g, ' ')} ${vv}`).join(', ')}</td></tr>);
                    })}</tbody></table>
                    <div className="pb-sub" style={{ padding: '10px 14px' }}>Open anomalies: first scan {c.first_scan.open_anomalies}; after the {c.applied.ok} automatic fixes {c.after_auto.open_anomalies}
                        ({c.after_auto.needs_review} for review); after review {c.final.open_anomalies}. Findings that are facts about the world rather than errors: {c.final.open_findings}.</div>
                </div></div>}

            <div className="card" style={{ marginTop: 16 }}><div className="card-header">7. Scaling the join: PPJoin (lecture p55-60)</div>
                <div className="card-body pb-text">Every capture of a registered vehicle against every registered plate on bigram Jaccard &ge; {m.ppjoin.threshold}: {m.ppjoin.verified} pairs verified instead of {m.ppjoin.pairs_all}
                    ({pbPct(m.ppjoin.reduction_ratio, 2)} pruned by prefix and position filtering), the same {m.ppjoin.matches} matches as nested loops ({String(m.ppjoin.same_answer_as_nested_loops)}),
                    in {m.ppjoin.seconds}s against {m.ppjoin.nested_loop_seconds}s.</div></div>
        </div>
    );
}

// ------------------------------------------------------------------
// Vibe Coding page (rubric 3)
// ------------------------------------------------------------------

function PBDiff({ text }) {
    if (!text) return <div className="pb-sub">no differences</div>;
    return (
        <pre className="pb-diff">{text.split('\n').map((l, i) => {
            const cls = l.startsWith('+++') || l.startsWith('---') ? 'pb-d-file' : l.startsWith('@@') ? 'pb-d-hunk'
                : l.startsWith('+') ? 'pb-d-add' : l.startsWith('-') ? 'pb-d-del' : '';
            return <div key={i} className={cls}>{l || ' '}</div>;
        })}</pre>
    );
}

function VibePage() {
    const [data, setData] = React.useState(null);
    const [open, setOpen] = React.useState({});
    React.useEffect(() => { pbApi('/api/v2/vibe').then(setData).catch(e => setData({ error: e.message })); }, []);
    if (data === null) return <div className="loading-text"><span className="spinner"></span>Loading the record...</div>;
    if (data.error) return <div className="empty-state">{data.error}</div>;
    const toggle = k => setOpen(Object.assign({}, open, { [k]: !open[k] }));
    return (
        <div className="page-enter">
            <div className="section-header">
                <h2>Vibe coding: prompts, generated code, and what we changed</h2>
                <div className="section-desc">
                    Each step's prompt is shown as it was given. The code it produced was committed unchanged as <span className="mono">generated(NN)</span>,
                    with a verbatim copy in <span className="mono">vibe/generated/</span>. Testing found what was wrong; each fix is its own <span className="mono">reviewed(NN)</span> commit,
                    whose message says what testing showed. Below, the diff highlights every change from the generated code to the code that runs now.
                    {data.counts && ` ${data.counts.generated} generated commits, ${data.counts.reviewed} reviewed.`}
                </div>
            </div>
            {data.steps.map(s => {
                const title = s.prompts.length ? s.prompts[0].title : `Step ${s.step}`;
                const changed = (s.files || []).filter(f => !f.unchanged);
                return (
                    <div className="card" key={s.step} style={{ marginBottom: 12 }}>
                        <div className="card-header" style={{ cursor: 'pointer' }} onClick={() => toggle(s.step)}>
                            <span>{title}</span>
                            <span className="pb-sub">{s.generated.length ? `generated ${s.generated.map(g => g.hash).join(', ')}` : ''}
                                {s.reviewed.length ? ` · ${s.reviewed.length} reviewed change${s.reviewed.length > 1 ? 's' : ''}` : (s.generated.length ? ' · no fix needed at review' : '')}
                                {(s.files || []).length ? ` · ${changed.length}/${s.files.length} files differ from generated` : ''} {open[s.step] ? '▴' : '▾'}</span>
                        </div>
                        {open[s.step] && (
                            <div className="card-body">
                                {s.prompts.map(p => (
                                    <div key={p.file}><div className="form-section-title">Prompt ({p.file})</div><pre className="pb-prompt">{p.text}</pre></div>))}
                                {s.reviewed.length > 0 && <div className="form-section-title" style={{ marginTop: 10 }}>Reviewed changes</div>}
                                {s.reviewed.map(r => (
                                    <div key={r.hash} className="pb-review">
                                        <div><span className="mono">{r.hash}</span> <b>{r.summary}</b> <span className="pb-sub">+{r.added || 0} / -{r.removed || 0}</span></div>
                                        <pre className="pb-prompt">{(r.body || '').split('\n').filter(l => !l.startsWith('Co-Authored-By') && !l.startsWith('Claude-Session')).join('\n').trim()}</pre>
                                        <button className="btn btn-ghost btn-sm" onClick={() => toggle(s.step + r.hash)}>{open[s.step + r.hash] ? 'Hide diff' : 'Show diff'}</button>
                                        {open[s.step + r.hash] && <PBDiff text={r.diff} />}
                                    </div>))}
                                {(s.files || []).length > 0 && <div className="form-section-title" style={{ marginTop: 10 }}>Generated code against today's code</div>}
                                {(s.files || []).map(f => (
                                    <div key={f.file} className="pb-review">
                                        <div><span className="mono">{f.file}</span> <span className="pb-sub">{f.generated_lines} lines generated; {f.unchanged ? 'unchanged' : `+${f.added} / -${f.removed} since`}</span>
                                            {' '}<button className="btn btn-ghost btn-sm" onClick={() => toggle(s.step + f.file)}>{open[s.step + f.file] ? 'Hide' : 'Show highlighted changes'}</button>
                                            {' '}<button className="btn btn-ghost btn-sm" onClick={() => toggle(s.step + f.file + ':gen')}>{open[s.step + f.file + ':gen'] ? 'Hide generated' : 'Generated code'}</button></div>
                                        {open[s.step + f.file] && <PBDiff text={f.diff} />}
                                        {open[s.step + f.file + ':gen'] && <pre className="pb-prompt" style={{ maxHeight: 420 }}>{f.generated}</pre>}
                                    </div>))}
                            </div>)}
                    </div>
                );
            })}
        </div>
    );
}

// ------------------------------------------------------------------
// Pieces the Part A pages embed
// ------------------------------------------------------------------

function PBVehicleExtras({ d, onNavigate, toast }) {
    const probable = d.probable_sightings || [];
    const excluded = d.excluded_sightings || [];
    const dym = d.did_you_mean;
    const [reverse, setReverse] = React.useState(false);
    if (!probable.length && !excluded.length && !dym && !d.canonical_mark) return null;
    return (
        <>
            {dym && (
                <div className="card card-full">
                    <div className="card-header">
                        <span>No register holds this plate. Did you mean... <PBDecision d={dym.decision} /></span>
                        {dym.from_read && <span className="pb-sub">judged from camera read {dym.from_read}: its OCR passes and what the camera saw</span>}
                    </div>
                    <div className="card-body" style={{ padding: 0 }}>
                        <table className="data-table"><thead><tr><th>Registered vehicle</th><th>Probability</th><th></th></tr></thead>
                            <tbody>{dym.candidates.map(c => (
                                <tr key={c.plate}><td><span className="mono">{c.plate}</span>
                                    <div className="pb-sub">{[c.registered.colour, c.registered.make, c.registered.model].filter(Boolean).join(' ')} &middot; {c.registered.owner}</div></td>
                                    <td><PBProb p={c.probability} /></td>
                                    <td><button className="btn btn-ghost btn-sm" onClick={() => pbOpenVehicle(c.plate, onNavigate, toast)}>View</button></td></tr>))}
                                <tr><td><em>none of these</em></td><td><PBProb p={dym.none_probability} /></td><td></td></tr>
                            </tbody></table>
                    </div>
                </div>)}
            {probable.length > 0 && (
                <div className="card card-full">
                    <div className="card-header">Probable sightings: reads recorded under another string that the matcher attributes here ({probable.length})</div>
                    <div className="card-body" style={{ padding: 0 }}>
                        <table className="data-table"><thead><tr><th>Read</th><th>Image</th><th>Recorded as</th><th>Where / when</th><th>P(this vehicle)</th></tr></thead>
                            <tbody>{probable.map(r => (
                                <tr key={r.read_id}><td>{r.read_id}</td><td><PBFrame src={r.frame} /></td><td className="mono">{r.recorded}</td>
                                    <td className="pb-sub">{r.place} &middot; {fmtDateTime(r.time)}</td><td><PBProb p={r.probability} /></td></tr>))}</tbody></table>
                    </div>
                </div>)}
            {excluded.length > 0 && (
                <div className="card card-full">
                    <div className="card-header">Reads of this plate set aside by cleansing ({excluded.length})</div>
                    <div className="card-body" style={{ padding: 0 }}>
                        <table className="data-table"><thead><tr><th>Read</th><th>Image</th><th>Where / when</th><th>Why</th></tr></thead>
                            <tbody>{excluded.map(r => (
                                <tr key={r.sighting_id}><td>{r.sighting_id}</td><td><PBFrame src={r.image} /></td>
                                    <td className="pb-sub">{r.place} &middot; {fmtDateTime(r.at)}</td><td><Badge type="red">{r.because}</Badge></td></tr>))}</tbody></table>
                    </div>
                </div>)}
            {d.canonical_mark && (
                <div className="card card-full">
                    <div className="card-header">
                        <span>Every read and record that may name this vehicle (approximate matching)</span>
                        <button className="btn btn-ghost btn-sm" onClick={() => setReverse(!reverse)}>{reverse ? 'Hide' : 'Show'}</button>
                    </div>
                    {reverse && <div className="card-body"><PBReverseLookup plate={d.canonical_mark} onNavigate={onNavigate} toast={toast} /></div>}
                </div>)}
        </>
    );
}

function PBUnresolvedGuess({ m }) {
    if (!m) return <span className="pb-sub">—</span>;
    if (m.status === 'unreadable') return <Badge type="neutral">unreadable (quarantined)</Badge>;
    if (m.status === 'unregistered') return <Badge type="orange">unregistered vehicle</Badge>;
    return (
        <span><PBDecision d={m.decision} />{' '}
            {m.top ? <span className="mono" style={{ fontSize: '0.8rem' }}>{m.top.plate} {pbPct(m.top.probability, 0)}</span> : null}
            {m.decision === 'ABSTAIN' ? <span className="pb-sub"> P(none) {pbPct(m.none_probability, 0)}</span> : null}</span>
    );
}
