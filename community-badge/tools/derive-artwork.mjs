// Derives artwork/card.jpg, the picture the badge embeds, from the approved artwork/template.png.
//
// The badge shows only one region of the template, always over a white rounded card. This tool
// cuts out that region, lays it on white and saves it as a JPEG. On the card that is the picture
// the badge showed before. The template must be a lossless PNG because its soft glow is stored as
// transparency; on the white card the picture needs none, so a JPEG can carry it in a small
// fraction of the size. The SVG draws the white rounded card and clips the picture just inside it.
//
// Owner tool. It needs the sharp package (0.34.5 was used), which the badge and its tests do not,
// so it is not part of the build or of CI. Node looks for sharp beside this file, so run it in a
// copy of community-badge inside a disposable workspace whose node_modules has sharp. Look at the
// result, then copy it to artwork/card.jpg and put the printed hash into derivedSha256 in
// artwork/provenance.json. The settings are read from that file's "artwork" entry.
//
//   node tools/derive-artwork.mjs <output.jpg>
import { readFile, writeFile } from 'node:fs/promises';
import { createHash } from 'node:crypto';
import sharp from 'sharp';

const output = process.argv[2];
if (!output) throw new Error('Usage: node tools/derive-artwork.mjs <output.jpg>');
const artwork = new URL('../artwork/', import.meta.url);
const spec = JSON.parse(await readFile(new URL('provenance.json', artwork), 'utf8')).artwork;
const sha256 = bytes => createHash('sha256').update(bytes).digest('hex');

const template = await readFile(new URL(spec.source, artwork));
if (sha256(template) !== spec.sourceSha256)
  throw new Error('artwork/' + spec.source + ' is not the recorded template (its sha256 is ' + sha256(template) +
    '). For new artwork, put that in sourceSha256 first.');
const { left, top, width, height } = spec.region;
const region = await sharp(template).extract({ left, top, width, height }).png().toBuffer();
const { format, ...encoding } = spec.encoding;
if (format !== 'jpeg') throw new Error('Only JPEG output is supported');
const derived = await sharp(region).flatten({ background: spec.card.fill }).jpeg(encoding).toBuffer();
await writeFile(output, derived);

// How far the saved picture is from the template, as the badge shows each on a light and a dark page:
// before, the template's region over the white card; after, the JPEG clipped inside the white card.
const card = Buffer.from('<svg xmlns="http://www.w3.org/2000/svg" width="' + width + '" height="' + height + '">' +
  '<rect width="' + width + '" height="' + height + '" rx="' + spec.card.radius + '" fill="' + spec.card.fill + '"/></svg>');
const before = background => sharp(card).composite([{ input: region }]).flatten({ background }).removeAlpha().raw().toBuffer();
const { inset, radius } = spec.pictureClip;
const clip = Buffer.from('<svg xmlns="http://www.w3.org/2000/svg" width="' + width + '" height="' + height + '">' +
  '<rect x="' + inset + '" y="' + inset + '" width="' + (width - 2 * inset) + '" height="' + (height - 2 * inset) +
  '" rx="' + radius + '" fill="#fff"/></svg>');
const picture = await sharp(derived).ensureAlpha().composite([{ input: clip, blend: 'dest-in' }]).png().toBuffer();
const after = background => sharp(card).composite([{ input: picture }]).flatten({ background }).removeAlpha().raw().toBuffer();
for (const [page, background] of [['light page', '#ffffff'], ['dark page', '#0d1117']]) {
  const a = await before(background), b = await after(background);
  let squares = 0, largest = 0, off = 0;
  for (let i = 0; i < a.length; i++) {
    const d = Math.abs(a[i] - b[i]);
    squares += d * d; largest = Math.max(largest, d); if (d > 8) off++;
  }
  const psnr = squares ? 10 * Math.log10(65025 * a.length / squares) : Infinity;
  console.log(page + ': PSNR ' + psnr.toFixed(1) + ' dB, largest difference ' + largest + ' of 255, ' +
    (100 * off / a.length).toFixed(2) + '% of values differ by more than 8');
}
console.log(spec.source + ': ' + template.length + ' bytes');
console.log(output + ': ' + derived.length + ' bytes, ' + width + 'x' + height + ', sha256 ' + sha256(derived));
if (spec.derivedSha256 && spec.derivedSha256 !== sha256(derived))
  console.log('Differs from the recorded ' + spec.derived + ' (' + spec.derivedSha256 + '). Another sharp version can change the bytes; compare the pictures before replacing it.');
