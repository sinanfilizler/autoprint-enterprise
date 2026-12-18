// Baski_PDF_Kaydet.jsx
// Açık Illustrator belgesini baskı PDF'i olarak kaydeder: küçük dosya, baskı kalitesi aynı.
//  - 900 ppi üstündeki görseller 600 ppi'ye bicubic küçültülür (600 dpi baskı için yeterli)
//  - Sıkıştırma ZIP (kayıpsız), JPEG yok
//  - "Illustrator düzenleme özelliklerini koru" KAPALI: PDF'in içine ayrıca .ai kopyası gömülmez
//  - Renk dönüşümü yok, saydamlık canlı (AutoPrint toplu PDF ayarlarıyla aynı)
// Kurulum: Illustrator > Presets > Scripts klasörüne kopyala, Dosya > Komut Dosyaları menüsünde çıkar.
// Belge açık kalır; kaydedilen PDF'i Illustrator'da düzenlemek için orijinal .ai'yi kullanın.

(function () {
    var OUT_DIR = Folder("~/Desktop/HOLIDAY TREASURES/CERAMIC ORDERS");

    function pdfOptions() {
        var po = new PDFSaveOptions();
        po.compatibility = PDFCompatibility.ACROBAT7;
        po.preserveEditability = false;
        po.generateThumbnails = false;
        po.viewAfterSaving = false;
        try { po.colorConversionID = ColorConversion.None; } catch (e) {}
        po.colorDownsamplingMethod = DownsampleMethod.BICUBICDOWNSAMPLE;
        po.colorDownsampling = 600;
        po.colorDownsamplingImageThreshold = 900;
        po.colorCompression = CompressionQuality.ZIP8BIT;
        po.grayscaleDownsamplingMethod = DownsampleMethod.BICUBICDOWNSAMPLE;
        po.grayscaleDownsampling = 600;
        po.grayscaleDownsamplingImageThreshold = 900;
        po.grayscaleCompression = CompressionQuality.ZIP8BIT;
        po.monochromeDownsamplingMethod = DownsampleMethod.NODOWNSAMPLE;
        po.compressArt = true;
        return po;
    }

    // Belge adına göre (heart/round) klasördeki en büyük numaranın bir fazlasını önerir
    function suggestName(docName) {
        var base = docName.replace(/\.(ai|pdf)$/i, "");
        if (/^(heart|round)print-\d+/i.test(base)) return base.replace(/_kucuk$/i, "");
        var kind = /round/i.test(base) ? "roundprint" : "heartprint";
        var max = 0, files = OUT_DIR.exists ? OUT_DIR.getFiles(kind + "-*.pdf") : [];
        for (var i = 0; i < files.length; i++) {
            var m = decodeURI(files[i].name).match(/-(\d+)/);
            if (m && +m[1] > max) max = +m[1];
        }
        return kind + "-" + (max + 1);
    }

    function run(doc, outPath) {
        var f = File(outPath);
        doc.saveAs(f, pdfOptions());
        return f;
    }

    // Test/otomasyon: $.global.BASKI_PDF_OUT verilirse soru sormadan oraya kaydeder
    if ($.global.BASKI_PDF_OUT) {
        var f0 = run(app.activeDocument, $.global.BASKI_PDF_OUT);
        $.global.BASKI_PDF_OUT = undefined;
        return f0.fsName;
    }

    if (app.documents.length === 0) { alert("Açık belge yok."); return; }
    var doc = app.activeDocument;
    var name = prompt("PDF adı (" + OUT_DIR.fsName + " klasörüne kaydedilir):", suggestName(doc.name));
    if (!name) return;
    name = name.replace(/\.pdf$/i, "");
    var out = File(OUT_DIR.fsName + "/" + name + ".pdf");
    if (out.exists && !confirm(name + ".pdf zaten var. Üzerine yazılsın mı?")) return;
    var f = run(doc, out.fsName);
    var mb = Math.round(f.length / 1048576);
    alert(name + ".pdf kaydedildi (" + mb + " MB).");
})();
