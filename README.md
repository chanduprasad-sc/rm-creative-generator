# RM Creative Generator — HDFC and SMC

The first question in the app is **Choose broker: HDFC or SMC**.

- **HDFC — Year End Bonanza:** Template3B.png is the blank; Template3.png is the reference. The existing HDFC layout is retained for all non-negative run counts.
- **SMC — Rain of Rewards:** Template1B_SMC.png is the blank; Template1_SMC.png is the reference. One SMC template is supplied, with no run-based rules. SMC does not require runs.

## Update an existing app

1. Extract `rm-creative-generator-hdfc-smc.zip`, or copy the contents of the local `streamlit-deploy` folder.
2. Upload its contents to the root of the existing GitHub app repository, preserving the folder structure. Replace the matching files.
3. Include both `assets/hdfc-year-end-bonanza.png` and `assets/smc-rain-of-rewards.png`, plus **all** files in `assets/fonts/`, including the new `Lato-Regular.ttf`.
4. Keep your existing Streamlit Secrets (`ANTHROPIC_API_KEY` and `CLAUDE_MODEL`). `USD_TO_INR` is no longer used and may be removed.
5. Allow Streamlit to redeploy, then generate a fresh creative. Reboot from Manage app if required.

Entrypoint: `streamlit_app.py`. Python: 3.11. Existing unused Festive/Monsoon assets can remain in GitHub; the current layout never selects them. The new ZIP contains only the active HDFC/SMC templates, app files and fonts. Switching brokers clears the previous creative and resets framing so an output cannot be mistaken for the other broker's result.

## HDFC layout

- One template for **all non-negative whole-number run values**. No run-based slabs were supplied for this contest.
- Output: **2884 × 3438 PNG**, reduced from the 5768 × 6876 source to keep processing practical on Streamlit.
- Square portrait on the left, background removed and placed over the supplied warm gradient. Gold frame is preserved.
- Large white RM name below the portrait, wrapping to two lines when needed.
- Optional details below the name: Branch, BM, CH, SH, RH, ZH. Only supplied fields are shown.
- Optional Reward Points appear as a gold highlighted row after the team details. A supplied zero is displayed.
- Large italic gold Total Runs value and white Total Fees value on the right.
- Fees retain the provided format: `100000` renders as `100000`, matching the reference; `1 LAKH` remains `1 LAKH`.
- When fees are missing, both the empty Total Fees heading and its separator are removed.
- Names, run counts and fees from the example image are not defaults or inferred values.

Example input:

```text
RM: Prateek Kulkarni
Runs: 100
Total fees: 100000
Branch: Pimpri Town
BM: Aakash Borse
CH: Sidheshwar Kale
RH: Rohit Rakibe
```

The portrait defaults to a closer face crop with a little shoulder visible. The face is centered horizontally at 48% of the frame height and targets 54% of its height, subject to hair/headroom limits. If face detection fails, an enlarged upper-subject crop is used.

## SMC layout

- Output: **2172 × 2872 PNG**, matching the supplied template resolution.
- Circular portrait with the original gold border and warm background.
- Centered uppercase gold RM name, white BM/AM and ZM/Branch rows, and a gold `SUBS FEES: value` line in the bottom badge.
- BM and AM share the first row; ZM and Branch share the second. Missing values, labels and unnecessary `|` separators are omitted.
- AM means Area Manager; ZM means Zonal Manager. They are separate fields, never substituted for CH/RH/ZH.
- Subscription fees are optional; the empty fee badge is removed when they are absent. A supplied zero is displayed.
- Optional Reward Points use a highlighted third row when supplied.
- Runs are not required and are not displayed on this SMC template. Other unsupported fields are reported by the app instead of being silently invented or reassigned.

Example SMC input:

```text
RM: Puspendu Ghosal
BM: Anirban Ganguly
AM: Rana Chatterjee
ZM: Mr. Pulin Behari Das
Branch: WBL - KOL - Poddar Court - 3
Subs fees: 1400
```

## Photo controls and reuse

**Adjust photo** offers zoom from **0.25× to 4×** and horizontal/vertical movement from **-150% to +150%** of the frame size. Click **Update photo** after changing the sliders, or **Reset framing** to restore the automatic crop. The creative is shown above these controls and can be downloaded as PNG. At extreme pan settings, the person can move fully outside the frame; reset brings them back.

The prepared background-removed portrait and face coordinates are kept in the user's Streamlit session, so reframing does not repeat background removal or call Claude. Identical trimmed details text reuses its extraction for the same broker and model in that session (including when changing the photo). Changed details, broker, or configured model require a new extraction. Session data is not shared between users, and it resets when the session ends.

The portrait transformation renders only the visible frame, so large zoom settings do not create enormous intermediate images.

Fonts are bundled for consistent rendering on desktop and Linux: Lilita One for HDFC names/fees, Lato Bold for HDFC team details and SMC names/fees, Lato Regular for SMC team rows, and Lato Black Italic for HDFC runs. OFL licenses are included. These closely approximate the examples; an exact typography match requires the designer's original font files.

## Implementation and template maintenance

`references/template-layouts.json` contains positions and styles, expressed against a 1000 × 1192 preview and scaled to the deployed PNG.

`assets/hdfc-year-end-bonanza.png` is preprocessed to remove the blank template's baked RM/Branch/BM/CH/RH labels. This allows omitted fields to stay genuinely empty. The original artwork and existing Total Runs / Total Fees headings are retained. To rebuild it locally:

```bash
python renderer/prepare_year_end_template.py /path/to/Template3B.png assets/hdfc-year-end-bonanza.png
```

Template preparation runs once before packaging, not during each generation. Background removal uses rembg; poster composition uses Pillow. Claude receives only the details text.

The SMC asset is similarly prepared once using `renderer/prepare_smc_template.py /path/to/Template1B_SMC.png assets/smc-rain-of-rewards.png`, removing the baked name, team and fee placeholders so optional fields remain clean.

## Output-focused interface

Token counts, model metadata, detected-details JSON and USD/INR cost displays have been removed from the interface. Claude is still used to extract new details text, but never for zooming, panning, resetting the photo or downloading the PNG. Removing a display alone does not reduce API billing; session reuse prevents redundant requests.

Do not upload real API keys, `.streamlit/secrets.toml`, portraits or generated output images to GitHub. The first generation after a fresh deployment can take longer while rembg downloads its model.
