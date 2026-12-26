// Draws pages with pdf-lib for the locked set, one JSON job per line.
const path = require("path");
const fs = require("fs");
const modules = process.argv[2];
const { PDFDocument, rgb, degrees, LineCapStyle } = require(path.join(modules, "pdf-lib"));
const fontkit = require(path.join(modules, "@pdf-lib/fontkit"));

const paint = (c) => rgb(c[0], c[1], c[2]);

async function draw(job) {
  const pdf = job.base ? await PDFDocument.load(Buffer.from(job.base, "base64")) : await PDFDocument.create();
  pdf.registerFontkit(fontkit);
  const fonts = {};
  for (const [n, ops] of job.pages.entries()) {
    const page = job.base ? pdf.getPage(job.at) : pdf.addPage(job.size);
    const h = page.getHeight();
    for (const o of ops) {
      if (o.kind === "text") {
        fonts[o.font] ??= await pdf.embedFont(fs.readFileSync(o.font), { subset: true });
        page.drawText(o.s, { x: o.x, y: h - o.y, size: o.size, font: fonts[o.font],
          color: paint(o.color), opacity: o.alpha, rotate: degrees(-o.angle) });
      } else if (o.kind === "box") {
        const [x0, y0, x1, y1] = o.box;
        page.drawRectangle({ x: x0, y: h - y1, width: x1 - x0, height: y1 - y0,
          ...(o.fill ? { color: paint(o.fill), opacity: o.alpha } : {}),
          ...(o.stroke ? { borderColor: paint(o.stroke), borderWidth: o.width } : {}),
          ...(o.blend ? { blendMode: o.blend } : {}) });
      } else if (o.kind === "path") {
        const d = o.points.map(([x, y], i) => `${i ? "L" : "M"} ${x} ${y}`).join(" ");
        page.drawSvgPath(d, { x: 0, y: h, borderColor: paint(o.color), borderWidth: o.width,
          borderLineCap: LineCapStyle.Round, borderOpacity: o.alpha });
      } else if (o.kind === "pic") {
        const [x0, y0, x1, y1] = o.box;
        const image = await pdf.embedPng(Buffer.from(o.png, "base64"));
        page.drawImage(image, { x: x0, y: h - y1, width: x1 - x0, height: y1 - y0 });
      } else if (o.kind === "field") {
        const [x0, y0, x1, y1] = o.box;
        const field = pdf.getForm().createTextField(o.name);
        field.setText(o.value);
        field.addToPage(page, { x: x0, y: h - y1, width: x1 - x0, height: y1 - y0,
          textColor: paint(o.color), backgroundColor: paint(o.back), borderWidth: 0 });
        field.setFontSize(o.size);
      }
    }
  }
  return Buffer.from(await pdf.save()).toString("base64");
}

require("readline").createInterface({ input: process.stdin }).on("line", (line) => {
  waiting = waiting.then(async () => process.stdout.write((await draw(JSON.parse(line))) + "\n"));
});
let waiting = Promise.resolve();
