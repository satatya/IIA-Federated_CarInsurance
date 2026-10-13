# 10 — Scorer and resolver: combine evidence, decide under uncertainty

**Prompt given to the assistant**

> Write `mediator/matching/scorer.py` and `mediator/matching/resolver.py`.
>
> **Scorer: a conditional logit over candidates plus "none of these"**
> (McFadden). For one read with candidates v₁…vₙ:
>
> - U(vᵢ) = w·f(vᵢ)
> - U(none) = b·g(read)
> - P = softmax over [U(v₁) … U(vₙ), U(none)]
>
> This gives "all vehicles approximately matching" with probabilities that sum
> to one with the abstain option, which is what the rubric asks for. It also
> keeps Part A's rule: no identity, no accusation.
>
> - Fit by maximum likelihood with L2 regularisation: scipy L-BFGS when
>   available, else numpy gradient descent. Standardise features on the
>   training set.
> - Then fit a single temperature on the validation set (calibration, lecture
>   p81).
> - Choose decision bands (τ_high, τ_low) on the validation set by **expected
>   cost**, not F1 (lecture p72):
>
>   | Outcome | Cost |
>   |---|---|
>   | Auto-attributing the wrong vehicle, or a vehicle when the truth is none | 20 |
>   | Review | 1 |
>   | Abstaining on a resolvable read | 3 |
>   | Correct auto | 0 |
>
>   Report the lecture's default bands (0.98 / 0.70) alongside.
> - Persist weights, scaler, temperature and bands to JSON.
>
> **Read features f(v)**
>
> - `plate_ll`: log Σ_h w_h·exp(−cost_ocr(h, v)) over the weighted OCR
>   hypotheses h (a mixture across OCR passes)
> - for the top hypothesis: Levenshtein similarity, bigram TF-IDF cosine and
>   bigram Jaccard
> - exact and lookalike flags
> - colour log-likelihood ratio, model agreement and body-type agreement. Each
>   is centred so that unknown is 0; context missing is neutral.
>
> **None features g:** constant, the best `plate_ll`, whether the top
> hypothesis is grammar-valid, and the OCR confidence.
>
> **Resolver** (`Resolver(registry, index, channel, colour_model, scorer)`)
>
> - `registry` maps canonical plate to {make, model, body_type, colour, owner,
>   chassis}.
> - `resolve(read)`, where a read has OCR passes and/or texts, seen colour,
>   make, model and type, and an OCR score. It:
>   1. builds the hypotheses
>   2. generates candidates (`PlateIndex`)
>   3. builds the features
>   4. returns ranked candidates with probability, band, channels, and
>      evidence: the noisy-channel explanation and how each context attribute
>      agreed
>   5. returns P(none) and the decision (AUTO / REVIEW / ABSTAIN)
>
>   Everything a UI needs to *show why*.
> - Live updates: `add_vehicle`, `remove_vehicle` and `update_vehicle` keep the
>   index and registry current.
>
> **RecordResolver**, for agency records whose plate matches no registered
> vehicle (cleansing A4). Its evidence:
>
> - the typing channel on the plate
> - chassis number (exact; the strongest key when present)
> - owner-name similarity
> - model agreement from the free-text description
> - colour agreement for police records
>
> Same conditional-logit machinery. It is trained on synthesised record errors
> drawn from the registry, with records of unregistered vehicles as the none
> class.
