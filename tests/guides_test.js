const G = require("PROJECT/server/static/guides.js");
let pass = 0, fail = 0; const ok = (n, c) => { console.log((c ? "PASS " : "FAIL ") + n); c ? pass++ : fail++; };
let seed = 7; const rnd = () => (seed = (seed * 1103515245 + 12345) & 0x7fffffff) / 0x7fffffff;
const rs = (n) => Array.from({ length: n }, () => "ACGT"[Math.floor(rnd() * 4)]).join("");
const seq = rs(3000);
// 1. every reported guide is really where it says, with a real PAM next to it (checked from the pasted strand)
for (const [sys, pam, sp, side] of [["SpCas9", /^[ACGT]GG$/, 20, 3], ["SaCas9", /^[ACGT][ACGT]G[AG][AG]T$/, 21, 3], ["Cas12a", /^TTT[ACG]$/, 20, 5]]) {
  const r = G.findGuides(seq, sys); let good = true;
  for (const g of r.guides) {
    const piece = seq.slice(g.start - 1, g.end);
    if (g.strand === "+") {
      const p = side === 3 ? seq.slice(g.end, g.end + g.pam.length) : seq.slice(g.start - 1 - g.pam.length, g.start - 1);
      if (piece !== g.spacer || p !== g.pam || !pam.test(p)) good = false;
    } else {
      const p = side === 3 ? G.revcomp(seq.slice(g.start - 1 - g.pam.length, g.start - 1)) : G.revcomp(seq.slice(g.end, g.end + g.pam.length));
      if (G.revcomp(piece) !== g.spacer || p !== g.pam || !pam.test(p)) good = false;
    }
    if (g.spacer.length !== sp) good = false;
  }
  ok(sys + ": " + r.guides.length + " guides all verified against the pasted strand", good && r.guides.length > 50);
}
// 2. count matches an independent brute force for NGG on both strands
const brute = (s) => { let n = 0; for (let i = 20; i + 3 <= s.length; i++) if (s[i + 1] === "G" && s[i + 2] === "G") n++; return n; };
ok("SpCas9 count equals brute force", G.findGuides(seq, "SpCas9").guides.length === brute(seq) + brute(G.revcomp(seq)));
// 3. cut position is 3 bases from the PAM
const g0 = G.findGuides(seq, "SpCas9").guides; 
ok("cut position: + strand is 3 before the PAM, - strand mirrors it", g0.every(g => g.strand === "+" ? g.cutpos === g.end - 3 : g.cutpos === g.start + 3));
// 4. range filter and input cleaning
const r = G.findGuides(seq, "SpCas9", 500, 800);
ok("range filter", r.guides.length > 0 && r.guides.every(g => g.start >= 500 && g.end <= 800));
ok("FASTA header, numbers, spaces and U are cleaned", G.clean(">x y\nacg 12\nuuu\n") === "ACGTTT");
ok("revcomp", G.revcomp("AACGT") === "ACGTT");
// 5. flags
const t = "ATTTTGCGCGCGCGCGCGCGAGG";   // contains TTTT, 20nt then AGG
const fl = G.findGuides(t, "SpCas9").guides.filter(g => g.strand === "+");
ok("TTTT flagged", fl.length === 1 && fl[0].flags.some(f => f.includes("TTTT")));
// 6. CpG island found in a planted region, none in AT-rich sequence
let bg = ""; while (bg.length < 1500) bg += "AATTATAATTTAATATTAAT";
const isl = G.cpgIslands(bg.slice(0, 700) + "CGCGGCGCCGCGGGCGCGCCGCGGCGCGCGGCCGCG".repeat(12) + bg.slice(700));
ok("planted CpG island found", isl.length === 1 && isl[0].start > 600 && isl[0].start < 760 && isl[0].end - isl[0].start > 300);
ok("no island in AT-rich DNA", G.cpgIslands(bg).length === 0);
ok("short input safe", G.cpgIslands("ACGT").length === 0 && G.findGuides("ACGT", "SpCas9").guides.length === 0);
console.log(`${pass}/${pass + fail} passed`);
