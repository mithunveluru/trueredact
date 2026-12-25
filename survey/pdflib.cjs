// Draws sheets with pdf-lib. One JSON job per line in, one base64 PDF per line out.
const fs = require("fs");
const lib = require(process.argv[2] + "/pdf-lib");
const fontkit = require(process.argv[2] + "/@pdf-lib/fontkit");
const { PDFDocument, rgb, degrees, BlendMode } = lib;

async function draw(job) {
  const doc = job.base
    ? await PDFDocument.load(Buffer.from(job.base, "base64"))
    : await PDFDocument.create();
  doc.registerFontkit(fontkit);
  const page = job.base ? doc.getPage(0) : doc.addPage(job.size);
  const h = job.size[1];
  const fonts = {}, pictures = {};
  for (const [k, p] of Object.entries(job.fonts))
    fonts[k] = await doc.embedFont(fs.readFileSync(p), {
      subset: false, // its subsets lose letters of some fonts,
      features: { kern: false, liga: false, clig: false, calt: false },
    });
  for (const [k, b] of Object.entries(job.pictures)) pictures[k] = await doc.embedPng(b);
  for (const o of job.ops) {
    if (o.kind === "text")
      page.drawText(o.s, {
        x: o.x, y: h - o.y, size: o.size, font: fonts[o.font],
        color: rgb(...o.color), opacity: o.alpha,
      });
    else if (o.kind === "rect") {
      const [x0, y0, x1, y1] = o.box;
      const a = (-o.angle * Math.PI) / 180;
      const cx = (x0 + x1) / 2, cy = h - (y0 + y1) / 2;
      const dx = -(x1 - x0) / 2, dy = -(y1 - y0) / 2;
      page.drawRectangle({
        x: cx + dx * Math.cos(a) - dy * Math.sin(a),
        y: cy + dx * Math.sin(a) + dy * Math.cos(a),
        width: x1 - x0, height: y1 - y0, rotate: degrees(-o.angle),
        color: o.fill ? rgb(...o.fill) : undefined, opacity: o.fill ? o.alpha : undefined,
        borderColor: o.stroke ? rgb(...o.stroke) : undefined,
        borderWidth: o.stroke ? o.width : 0,
        blendMode: o.blend ? BlendMode[o.blend] : undefined,
      });
    } else if (o.kind === "line")
      for (let i = 1; i < o.points.length; i++)
        page.drawLine({
          start: { x: o.points[i - 1][0], y: h - o.points[i - 1][1] },
          end: { x: o.points[i][0], y: h - o.points[i][1] },
          thickness: o.width, color: rgb(...o.color), lineCap: o.cap, opacity: o.alpha,
        });
    else if (o.kind === "picture") {
      const [x0, y0, x1, y1] = o.box;
      page.drawImage(pictures[o.look], { x: x0, y: h - y1, width: x1 - x0, height: y1 - y0 });
    }
  }
  doc.setCreationDate(new Date(0));
  doc.setModificationDate(new Date(0));
  return Buffer.from(await doc.save()).toString("base64");
}

(async () => {
  for await (const line of require("readline").createInterface({ input: process.stdin }))
    process.stdout.write((await draw(JSON.parse(line))) + "\n");
})();
