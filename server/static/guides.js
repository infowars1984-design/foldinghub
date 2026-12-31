// Guide finder logic. Runs in the browser (and in Node for testing). No data is sent anywhere.
(function (root) {
  const IUPAC = { A: "A", C: "C", G: "G", T: "T", R: "AG", Y: "CT", S: "CG", W: "AT", K: "GT", M: "AC", B: "CGT", D: "AGT", H: "ACT", V: "ACG", N: "ACGT" };
  const SYSTEMS = {
    SpCas9: { pam: "NGG", spacer: 20, side: 3, note: "Most common. dSpCas9 plus an effector is too large for one AAV." },
    SaCas9: { pam: "NNGRRT", spacer: 21, side: 3, note: "Smaller, so dSaCas9 plus a small effector can fit in one AAV." },
    Cas12a: { pam: "TTTV", spacer: 20, side: 5, note: "PAM comes first (5 prime). Makes its own guide array." },
  };
  const COMP = { A: "T", C: "G", G: "C", T: "A", N: "N" };
  const clean = (s) => s.replace(/^>.*$/gm, "").replace(/[^A-Za-z]/g, "").toUpperCase().replace(/U/g, "T");
  const revcomp = (s) => s.split("").reverse().map((c) => COMP[c] || "N").join("");
  const pamMatch = (pam, s) => pam.length === s.length && [...pam].every((p, i) => IUPAC[p].includes(s[i]));
  const gc = (s) => (s.split("").filter((c) => c === "G" || c === "C").length / s.length) * 100;

  function flags(sp) {
    const f = [];
    const g = gc(sp);
    if (g < 40) f.push("low GC"); if (g > 70) f.push("high GC");
    if (sp.includes("TTTT")) f.push("TTTT (stops U6 promoter)");
    if (/(.)\1{4,}/.test(sp)) f.push("long repeat");
    if (sp.includes("N")) f.push("unknown base");
    return f;
  }

  function scan(seq, sys, strand) {
    const { pam, spacer, side } = SYSTEMS[sys], L = seq.length, out = [];
    const s = strand === "+" ? seq : revcomp(seq);
    for (let i = 0; i + pam.length <= L; i++) {
      if (!pamMatch(pam, s.slice(i, i + pam.length))) continue;
      const a = side === 3 ? i - spacer : i + pam.length, b = a + spacer;
      if (a < 0 || b > L) continue;
      const sp = s.slice(a, b);
      const [from, to] = strand === "+" ? [a + 1, b] : [L - b + 1, L - a];       // 1-based on the pasted strand
      const tssDistCut = strand === "+" ? (side === 3 ? b - 3 : a + 18) : (side === 3 ? L - (b - 3) + 1 : L - (a + 18) + 1);
      out.push({ system: sys, strand, start: from, end: to, spacer: sp, pam: s.slice(i, i + pam.length), gc: Math.round(gc(sp)), flags: flags(sp), cutpos: tssDistCut });
    }
    return out;
  }

  function findGuides(text, sys, from, to) {
    const seq = clean(text);
    let g = scan(seq, sys, "+").concat(scan(seq, sys, "-"));
    if (from || to) g = g.filter((x) => x.start >= (from || 1) && x.end <= (to || seq.length));
    g.sort((x, y) => x.start - y.start);
    return { length: seq.length, guides: g };
  }

  // CpG islands (Gardiner-Garden and Frommer): 200 bp windows, GC over 50 percent, observed/expected CpG over 0.6; overlapping windows are merged.
  function cpgIslands(text) {
    const s = clean(text), W = 200, hits = [];
    if (s.length < W) return [];
    for (let i = 0; i + W <= s.length; i += 10) {
      const w = s.slice(i, i + W);
      const c = (w.match(/C/g) || []).length, g = (w.match(/G/g) || []).length, cg = (w.match(/CG/g) || []).length;
      const oe = c && g ? (cg * W) / (c * g) : 0;
      if ((c + g) / W > 0.5 && oe > 0.6) hits.push([i + 1, i + W]);
    }
    const merged = [];
    for (const h of hits) {
      const last = merged[merged.length - 1];
      if (last && h[0] <= last[1] + 1) last[1] = Math.max(last[1], h[1]); else merged.push([...h]);
    }
    return merged.map(([a, b]) => ({ start: a, end: b, cpgs: (s.slice(a - 1, b).match(/CG/g) || []).length }));
  }

  const api = { SYSTEMS, clean, revcomp, findGuides, cpgIslands };
  if (typeof module !== "undefined" && module.exports) module.exports = api; else root.Guides = api;
})(typeof window !== "undefined" ? window : globalThis);
