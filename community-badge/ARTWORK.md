# Badge artwork and provenance

The committed artwork/template.png is the approved visual base with placeholders removed so code can render current counts. Earlier design and ear-stacking reference images remain preserved locally; they are not runtime inputs.

The badge does not embed the template itself. It embeds artwork/card.jpg, which tools/derive-artwork.mjs makes from it: the region the badge shows (2135×470 of the template's 2172×724, at full resolution), laid on white and saved as a JPEG at quality 88 without colour subsampling. The badge always drew a white rounded card beneath the template, so on the card this is the same picture, in 88,569 bytes instead of 1,161,702; most of the template's size was its soft glow stored as transparency, which is plain white once it lies on the card. A JPEG has no transparency, so the SVG rounds the white card and the picture on it together, with one mask in the shape of the card. Outside those corners the template is empty (its opacity there is at most 2 of 255). The source and result hashes, the region and the encoder settings are in the "artwork" entry of artwork/provenance.json, and the tests check the committed files against them.

The picture is a JPEG although a WebP of the same quality is half the size: every SVG viewer shows a JPEG, and one common renderer (librsvg) drew the badge without its picture when it was WebP.

To change the artwork, replace template.png, update that entry, run the tool in a workspace that has sharp installed, compare the result with the template by eye, and commit both files with the new hashes.

Flags are the original famfamfam images by Mark James, published as public domain, from the revision and per-image hashes in artwork/provenance.json. Nunito ExtraBold 800 outlines are derived from @fontsource/nunito 5.3.0 under the SIL Open Font License 1.1; retain artwork/NUNITO-LICENSE.txt and the source hash. No external font or image request is needed to display the SVG.

The existing template was created through the image-generation/editing workflow. Deriving card.jpg changed no artwork or layout.
