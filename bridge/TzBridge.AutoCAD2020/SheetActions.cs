using System;
using System.IO;
using System.Linq;
using Autodesk.AutoCAD.ApplicationServices;
using Autodesk.AutoCAD.Colors;
using Autodesk.AutoCAD.DatabaseServices;
using Autodesk.AutoCAD.Geometry;
using Autodesk.AutoCAD.PlottingServices;
using Newtonsoft.Json.Linq;
using AcApp = Autodesk.AutoCAD.ApplicationServices.Application;

namespace TzBridge
{
    internal static partial class CadActions
    {
        private static string FindIsoMedia(PlotSettingsValidator psv, PlotSettings ps, double pw, double ph, out PlotRotation rot)
        {
            psv.SetPlotConfigurationName(ps, "DWG To PDF.pc3", null);
            psv.RefreshLists(ps);
            var media = psv.GetCanonicalMediaNameList(ps);
            string direct = string.Format(System.Globalization.CultureInfo.InvariantCulture, "{0:F2}_x_{1:F2}", pw, ph);
            string swapped = string.Format(System.Globalization.CultureInfo.InvariantCulture, "{0:F2}_x_{1:F2}", ph, pw);
            foreach (string m in media)
            {
                if (m.IndexOf("ISO_full_bleed", StringComparison.OrdinalIgnoreCase) >= 0 && m.Contains(direct))
                {
                    rot = PlotRotation.Degrees000;
                    return m;
                }
            }
            foreach (string m in media)
            {
                if (m.IndexOf("ISO_full_bleed", StringComparison.OrdinalIgnoreCase) >= 0 && m.Contains(swapped))
                {
                    rot = PlotRotation.Degrees090;
                    return m;
                }
            }
            foreach (string m in media)
            {
                if (m.Contains(direct))
                {
                    rot = PlotRotation.Degrees000;
                    return m;
                }
            }
            throw new BridgeFault("INVALID_PARAMS", "No matching DWG To PDF.pc3 media for " + direct);
        }

        private static void EnsurePlotLayer(Database db, Transaction tr, string name, bool plottable)
        {
            var lt = (LayerTable)tr.GetObject(db.LayerTableId, OpenMode.ForRead);
            if (lt.Has(name))
            {
                var rec = (LayerTableRecord)tr.GetObject(lt[name], OpenMode.ForWrite);
                rec.IsPlottable = plottable;
                return;
            }
            lt.UpgradeOpen();
            var layer = new LayerTableRecord
            {
                Name = name,
                Color = Color.FromColorIndex(ColorMethod.ByAci, 7),
                LinetypeObjectId = db.ContinuousLinetype,
                IsPlottable = plottable
            };
            lt.Add(layer);
            tr.AddNewlyCreatedDBObject(layer, true);
        }

        private static void AddPaperRect(Transaction tr, BlockTableRecord ps, string layer, double x0, double y0, double x1, double y1)
        {
            var pl = new Polyline(4);
            pl.AddVertexAt(0, new Point2d(x0, y0), 0, 0, 0);
            pl.AddVertexAt(1, new Point2d(x1, y0), 0, 0, 0);
            pl.AddVertexAt(2, new Point2d(x1, y1), 0, 0, 0);
            pl.AddVertexAt(3, new Point2d(x0, y1), 0, 0, 0);
            pl.Closed = true;
            pl.Layer = layer;
            ps.AppendEntity(pl);
            tr.AddNewlyCreatedDBObject(pl, true);
        }

        private static void AddPaperText(Transaction tr, BlockTableRecord ps, string layer, string text, double x, double y, double height)
        {
            if (string.IsNullOrWhiteSpace(text)) return;
            var t = new DBText
            {
                TextString = text,
                Position = new Point3d(x, y, 0),
                Height = height,
                Layer = layer
            };
            ps.AppendEntity(t);
            tr.AddNewlyCreatedDBObject(t, true);
        }

        internal static JObject PlotSheetPdf(JObject p)
        {
            var srcDoc = AcApp.DocumentManager.MdiActiveDocument;
            if (srcDoc == null) throw new BridgeFault("NO_DOCUMENT", "No active AutoCAD document.");
            string expectedDoc = (string)p["expected_doc"];
            if (!string.IsNullOrEmpty(expectedDoc))
            {
                string currentId = srcDoc.Database.UnmanagedObject.ToInt64().ToString("X");
                if (!string.Equals(currentId, expectedDoc, StringComparison.OrdinalIgnoreCase))
                    throw new BridgeFault("DOCUMENT_MISMATCH", "Active database changed.");
            }

            string pdfPath = RequiredString(p, "temp_pdf");
            double pw = Number(p["paper_width_mm"]);
            double ph = Number(p["paper_height_mm"]);
            double scale = Number(p["scale"]);
            var bb = p["bbox_mm"] as JArray;
            if (bb == null || bb.Count != 4) throw Invalid("bbox_mm");
            double x0 = Number(bb[0]), y0 = Number(bb[1]), x1 = Number(bb[2]), y1 = Number(bb[3]);
            bool keepLayout = p["keep_layout"] != null && (bool)p["keep_layout"];
            string layoutName = (string)p["layout_name"] ?? ("TZ_PLOT_" + Guid.NewGuid().ToString("N").Substring(0, 6).ToUpperInvariant());
            string title = (string)p["title"] ?? "";
            string subtitle = (string)p["subtitle"] ?? "";
            string sheetCode = (string)p["sheet_code"] ?? "";
            string headerLeft = (string)p["header_left"] ?? "";
            string headerRight = (string)p["header_right"] ?? "";

            string tempDwg = null;
            Document plotDoc = srcDoc;
            bool openedCopy = false;

            try
            {
                if (!keepLayout)
                {
                    tempDwg = Path.Combine(Path.GetTempPath(), "tz_plot_" + Guid.NewGuid().ToString("N") + ".dwg");
                    using (srcDoc.LockDocument())
                    using (var clone = srcDoc.Database.Wblock())
                    {
                        clone.SaveAs(tempDwg, DwgVersion.Current);
                    }
                    plotDoc = AcApp.DocumentManager.Open(tempDwg, false);
                    AcApp.DocumentManager.MdiActiveDocument = plotDoc;
                    openedCopy = true;
                }

                string chosenMedia;
                PlotRotation chosenRot;
                ObjectId layoutId;
                using (plotDoc.LockDocument())
                {
                    var db = plotDoc.Database;
                    var lm = LayoutManager.Current;
                    if (lm.LayoutExists(layoutName))
                    {
                        if (string.Equals(lm.CurrentLayout, layoutName, StringComparison.OrdinalIgnoreCase))
                            lm.CurrentLayout = "Model";
                        lm.DeleteLayout(layoutName);
                    }
                    layoutId = lm.CreateLayout(layoutName);
                    lm.CurrentLayout = layoutName;

                    using (var tr = db.TransactionManager.StartTransaction())
                    {
                        EnsurePlotLayer(db, tr, "PAPER_FRAME", true);
                        EnsurePlotLayer(db, tr, "PAPER_LABEL", true);
                        EnsurePlotLayer(db, tr, "T30_VIEWPORT", false);

                        var layout = (Layout)tr.GetObject(layoutId, OpenMode.ForWrite);
                        var psBtr = (BlockTableRecord)tr.GetObject(layout.BlockTableRecordId, OpenMode.ForWrite);

                        // Remove auto-generated default paper-space viewports (keep viewport #1 paper space itself)
                        bool skippedFirst = false;
                        foreach (ObjectId oid in psBtr)
                        {
                            var ent = tr.GetObject(oid, OpenMode.ForRead) as Viewport;
                            if (ent == null) continue;
                            if (!skippedFirst) { skippedFirst = true; continue; }
                            ent.UpgradeOpen();
                            ent.Erase();
                        }

                        // Paper border & titleblock (10 mm margin, 22 mm bottom title strip, 8 mm top header)
                        double m = 10.0, topH = 8.0, botH = 22.0;
                        double fx0 = m, fy0 = m, fx1 = pw - m, fy1 = ph - m;
                        double vpX0 = fx0 + 2.0, vpY0 = fy0 + botH + 2.0, vpX1 = fx1 - 2.0, vpY1 = fy1 - topH - 2.0;

                        AddPaperRect(tr, psBtr, "PAPER_FRAME", fx0, fy0, fx1, fy1);
                        AddPaperRect(tr, psBtr, "PAPER_FRAME", fx0, fy0, fx1, fy0 + botH);
                        AddPaperText(tr, psBtr, "PAPER_LABEL", title, fx0 + 4.0, fy0 + 11.5, 5.0);
                        AddPaperText(tr, psBtr, "PAPER_LABEL", subtitle, fx0 + 4.0, fy0 + 4.0, 3.2);
                        AddPaperText(tr, psBtr, "PAPER_LABEL", sheetCode + "  1:" + scale.ToString("G", System.Globalization.CultureInfo.InvariantCulture), fx1 - 58.0, fy0 + 8.0, 4.0);
                        AddPaperText(tr, psBtr, "PAPER_LABEL", headerLeft, fx0 + 3.0, fy1 - 5.5, 2.8);
                        AddPaperText(tr, psBtr, "PAPER_LABEL", headerRight, fx1 - 65.0, fy1 - 5.5, 2.8);

                        var vp = new Viewport
                        {
                            CenterPoint = new Point3d((vpX0 + vpX1) * 0.5, (vpY0 + vpY1) * 0.5, 0),
                            Width = vpX1 - vpX0,
                            Height = vpY1 - vpY0,
                            ViewDirection = Vector3d.ZAxis,
                            ViewTarget = new Point3d((x0 + x1) * 0.5, (y0 + y1) * 0.5, 0),
                            ViewCenter = Point2d.Origin,
                            ViewHeight = (vpY1 - vpY0) * scale,
                            CustomScale = 1.0 / scale,
                            Layer = "T30_VIEWPORT"
                        };
                        psBtr.AppendEntity(vp);
                        tr.AddNewlyCreatedDBObject(vp, true);
                        vp.On = true;
                        vp.Locked = true;
                        vp.UpdateDisplay();

                        var psv = PlotSettingsValidator.Current;
                        using (var ps = new PlotSettings(layout.ModelType))
                        {
                            ps.CopyFrom(layout);
                            chosenMedia = FindIsoMedia(psv, ps, pw, ph, out chosenRot);
                            psv.SetPlotConfigurationName(ps, "DWG To PDF.pc3", chosenMedia);
                            psv.SetPlotPaperUnits(ps, PlotPaperUnit.Millimeters);
                            psv.SetPlotWindowArea(ps, new Extents2d(0.0, 0.0, pw, ph));
                            psv.SetPlotType(ps, Autodesk.AutoCAD.DatabaseServices.PlotType.Window);
                            psv.SetPlotCentered(ps, true);
                            psv.SetUseStandardScale(ps, true);
                            psv.SetStdScaleType(ps, StdScaleType.StdScale1To1);
                            psv.SetPlotRotation(ps, chosenRot);
                            try { psv.SetCurrentStyleSheet(ps, "monochrome.ctb"); } catch { }
                            layout.CopyFrom(ps);
                        }
                        tr.Commit();
                    }

                    object oldBg = AcApp.GetSystemVariable("BACKGROUNDPLOT");
                    try
                    {
                        AcApp.SetSystemVariable("BACKGROUNDPLOT", 0);
                        var pi = new PlotInfo { Layout = layoutId };
                        var piv = new PlotInfoValidator { MediaMatchingPolicy = MatchingPolicy.MatchEnabled };
                        piv.Validate(pi);
                        if (PlotFactory.ProcessPlotState != ProcessPlotState.NotPlotting)
                            throw new BridgeFault("PLOT_BUSY", "AutoCAD PlotFactory is busy.");
                        using (var engine = PlotFactory.CreatePublishEngine())
                        {
                            var ppi = new PlotPageInfo();
                            engine.BeginPlot(null, null);
                            engine.BeginDocument(pi, plotDoc.Name, null, 1, true, pdfPath);
                            engine.BeginPage(ppi, pi, true, null);
                            engine.BeginGenerateGraphics(null);
                            engine.EndGenerateGraphics(null);
                            engine.EndPage(null);
                            engine.EndDocument(null);
                            engine.EndPlot(null);
                        }
                    }
                    finally
                    {
                        try { AcApp.SetSystemVariable("BACKGROUNDPLOT", oldBg); } catch { }
                    }
                }

                return new JObject
                {
                    ["pdf_path"] = pdfPath,
                    ["layout_name"] = layoutName,
                    ["media"] = chosenMedia,
                    ["isolated_copy"] = openedCopy,
                    ["scale"] = scale,
                    ["paper_mm"] = new JArray(pw, ph),
                    ["bbox_mm"] = new JArray(x0, y0, x1, y1)
                };
            }
            finally
            {
                if (openedCopy && plotDoc != null && plotDoc != srcDoc)
                {
                    try { AcApp.DocumentManager.MdiActiveDocument = srcDoc; } catch { }
                    try { plotDoc.CloseAndDiscard(); } catch { }
                }
                if (!string.IsNullOrEmpty(tempDwg))
                {
                    try { if (File.Exists(tempDwg)) File.Delete(tempDwg); } catch { }
                }
            }
        }
    }
}
