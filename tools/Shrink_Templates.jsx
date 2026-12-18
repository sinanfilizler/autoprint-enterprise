// Shrink_Templates.jsx
// Şablonlardaki gereğinden yüksek çözünürlüklü görselleri (THRESH ppi üstü) TARGET ppi'ye
// indirir (Illustrator Rasterize, saydamlık ve renk modu korunur). Yazılar, kalıp çizgileri,
// nesne adları ve sıralama değişmez.
//
// Girdi ($.global, osascript'ten verilir):
//   SHRINK_LIST  : her satırı "kaynak.ai<TAB>hedef.ai" olan metin dosyası
//   SHRINK_LOG   : her dosya için bir JSON satırı yazılan log dosyası
// Hedef kaynakla aynı olabilir (yerinde küçültme); yedeği çağıran taraf alır.

(function () {
    var TARGET = 600, THRESH = 900;

    function ppiOf(r) {
        var m = r.matrix;
        return 72 / Math.sqrt(m.mValueA * m.mValueA + m.mValueB * m.mValueB);
    }

    // Yapı imzası: ad verilmiş tüm nesneler + tür sayıları. Önce/sonra aynı olmalı.
    function signature(d) {
        var names = [];
        for (var i = 0; i < d.pageItems.length; i++) {
            var it = d.pageItems[i];
            if (it.name) names.push(it.typename + ":" + it.name);
        }
        names.sort();
        return "paths=" + d.pathItems.length + " texts=" + d.textFrames.length +
            " groups=" + d.groupItems.length + " rasters=" + d.rasterItems.length +
            " placed=" + d.placedItems.length + " named=" + names.join("|");
    }

    function esc(s) { return String(s).replace(/\\/g, "\\\\").replace(/"/g, '\\"').replace(/[\r\n\t]/g, " "); }

    function shrinkDoc(d) {
        var res = [], items = [];
        for (var i = 0; i < d.rasterItems.length; i++) items.push(d.rasterItems[i]);
        for (var i = 0; i < items.length; i++) {
            var r = items[i], ppi = ppiOf(r);
            if (ppi <= THRESH) continue;
            var lay = r.layer, layLocked = lay.locked, layVisible = lay.visible;
            var nm = r.name, locked = r.locked, hidden = r.hidden, op = r.opacity, bm = r.blendingMode;
            lay.locked = false; lay.visible = true; r.locked = false; r.hidden = false;
            var o = new RasterizeOptions();
            o.resolution = TARGET; o.transparency = true; o.backgroundBlack = false;
            o.antiAliasingMethod = AntiAliasingMethod.ARTOPTIMIZED; o.clippingMask = false; o.padding = 0;
            var nr = d.rasterize(r, r.visibleBounds, o);
            nr.name = nm; nr.opacity = op; nr.blendingMode = bm;
            nr.hidden = hidden; nr.locked = locked;
            lay.locked = layLocked; lay.visible = layVisible;
            res.push(Math.round(ppi) + ">" + Math.round(ppiOf(nr)));
        }
        return res;
    }

    var lf = File($.global.SHRINK_LIST); lf.encoding = "UTF-8"; lf.open("r");
    var lines = lf.read().split(/\r?\n/); lf.close();
    var log = File($.global.SHRINK_LOG); log.encoding = "UTF-8"; log.open("a");
    var ok = 0, fail = 0;
    app.userInteractionLevel = UserInteractionLevel.DONTDISPLAYALERTS;
    for (var k = 0; k < lines.length; k++) {
        if (!lines[k]) continue;
        var parts = lines[k].split("\t"), src = parts[0], dst = parts[1] || parts[0];
        var d = null, line;
        try {
            d = app.open(File(src));
            var before = signature(d);
            var changed = shrinkDoc(d);
            var after = signature(d);
            if (changed.length) {
                var so = new IllustratorSaveOptions();
                so.pdfCompatible = true;  // şablonlar küçük; Finder önizlemesi ve doğrulama için PDF kopyası kalsın
                so.compressed = true;
                so.embedICCProfile = false;
                d.saveAs(File(dst), so);
            }
            line = '{"src":"' + esc(src) + '","ok":true,"changed":"' + changed.join(",") +
                '","same_structure":' + (before === after) +
                (before === after ? "" : ',"before":"' + esc(before) + '","after":"' + esc(after) + '"') + "}";
            ok++;
        } catch (e) {
            line = '{"src":"' + esc(src) + '","ok":false,"error":"' + esc(e) + " line " + e.line + '"}';
            fail++;
        }
        try { if (d) d.close(SaveOptions.DONOTSAVECHANGES); } catch (x) {}
        log.writeln(line);
        if (k % 20 === 0) $.gc();
    }
    log.close();
    app.userInteractionLevel = UserInteractionLevel.DISPLAYALERTS;
    return ok + " ok, " + fail + " hata";
})();
