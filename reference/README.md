# Transaction ROI planning kit

Open Product-Blueprint.md for the full plan. Sources are linked in the document and listed in sources.json.

## Run the worked example

Extract the archive and open a terminal in the extracted directory. Python 3.10 or newer is sufficient. No network calls or dependencies are needed.

~~~sh
python evaluate.py
python -m unittest -v
~~~

On Windows you can substitute py for python. The first command reads journey.json, applies packs/chat.json, compares the evidence bases and then adds reversal.json. Expected ROI is unavailable for observed benefit, +20% with the modelled closure value, −20% in the friction scenario and −260% following reversal in that scenario. The second command runs synthetic tests. Numbers are deliberately illustrative.

The test suite iterates over the seven packs and exercises five labels in each. To explore sensitivity, change the looped effect in a copy of the chat pack. Changing the assumed penalty from 1 to 10 changes net to −9.50. Restore the original fixtures before rerunning the tests.

## Limits

This is an executable specification of part of a design, for trusted synthetic input only. One policy, currency and tenant per call. Each task is a normalized final snapshot. Match flags, charge fields, allocated cost and labour are supplied. The example does not infer them from raw conversations. The first matching rule wins. A conflict or missing match leaves the record pending. Missing required cost or evidence fields abort the example. Effects excluded by the scenario toggle are omitted. Observed-only reporting suppresses full ROI where modelled benefit is needed. The demo assumes no other economic effects. Reversals remove the keyed effect in a derived projection. The original files remain intact.

The other six policies demonstrate distinct evidence fields, rates and task types. They use minimal example rules and are not approved operational guidance. No persistent release registry, live adapters, security boundary, external AI or real customer data is included. The blueprint describes production work remaining.
