# Folding Hub: dataset roadmap

Last updated: 2026-12-31.

## Goal

Build a complete, open and trustworthy atlas of computational predictions for MAGEL2, Schaaf-Yang syndrome (SYS) and the Prader-Willi syndrome (PWS) region (15q11-q13), then extend it to other conditions on request.

The target is "most complete and trustworthy", not "largest". Unvalidated predictions in bulk are not useful to laboratories. All outputs are hypotheses for researchers to check, not findings and not medical advice.

## What researchers have told us

- MAGEL2 is mostly intrinsically disordered, so single-structure predictions have limited use on their own. Only small pieces have published structures.
- Useful compute: predictions of binding sites between MAGEL2 and its partner proteins, once partners are known.
- Useful compute: effects of SYS truncations, especially in or near the MAGE homology domain (amino acids 1027-1195).
- In PWS the affected proteins and noncoding RNAs are missing rather than mutated, so misfolding questions are mainly SYS questions.
- Drug repurposing is already being worked on by other groups. We do not lead with docking.

## Principles

1. **Validate first.** Reproduce a known case (for example a published MAGEL2/USP7 structure) and report how close we get before releasing anything.
2. **Full provenance.** Every record keeps the exact sequence, software and version, settings, both workers' results and confidence scores (ipTM, pLDDT).
3. **Two independent workers** must agree before a result is published.
4. **Versioned releases** with a DOI (for example on Zenodo), license CC BY 4.0, dated versions.
5. **Clear schema:** CIF structures, CSV tables, JSON metadata, and a data dictionary.
6. **Public sequences only.** No patient or family genetic data in any job or dataset.
7. **Scope by request.** Add genes and conditions when a laboratory or family group asks.

## Phases

### Phase 0: now
- Site live; code on GitHub (MIT); data license CC BY 4.0.
- CRISPR guide design and docking running; results wait on a second independent worker.
- First real Boltz test on an NVIDIA GPU.

### Phase 1: MAGEL2 core (weeks 1-8)
Estimated 200-700 Boltz predictions:
- MAGEL2 with known partners (BioGRID, IntAct, STRING, published interactomes): about 50-150.
- SYS truncation variants (ClinVar and literature): about 50-200.
- MAGE homology domain missense variants (ClinVar, gnomAD): about 100-300.
- Validation set (published complexes such as USP7, YTHDF1/2/3, necdin family): about 10-30.

Deliverables: a one-page validation note; release v0.1 with schema and data dictionary.

### Phase 2: PWS-region atlas (months 2-6)
- Models of proteins encoded in 15q11-q13 and their known partners.
- ClinVar variants for these genes.
- Verified CRISPR guide tables for PWS-region genes.
- Release v0.2 or v1.0.

### Phase 3: other conditions by request (months 6-12)
- Add genes only on request. A few hundred well-checked entries per field are worth more than thousands unchecked.

### Phase 4: data paper
- Short data paper co-authored with a scientist who can vouch for the methods.

## Measured timings (2026-12-31)

- CRISPR run: median about 9 s, mean about 15 s.
- Docking (Vina) run: median about 83 s, mean about 120 s.
- Boltz: untested; estimate 5-30 minutes per complex on a 3090 or 5090-class GPU.

## Design decisions

- No GPU docking engine for now: docking is not the priority, GPUs are better spent on Boltz, and GPU docking scores differ from CPU Vina, which complicates verification.
- No phone or browser worker for now: small contribution, extra maintenance, and CRISPR needs large chromosome files.
- Integrated GPUs are not useful for the current engines.
