using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using Autodesk.AutoCAD.ApplicationServices;
using Autodesk.AutoCAD.DatabaseServices;
using Autodesk.AutoCAD.Geometry;
using Newtonsoft.Json.Linq;
using AcApp = Autodesk.AutoCAD.ApplicationServices.Core.Application;

namespace TzBridge
{
    internal static partial class CadActions
    {
        private static readonly HashSet<string> AllowedGetVars = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            "ACADVER", "CMDACTIVE", "TILEMODE", "CVPORT", "DBMOD",
            "UCSORG", "UCSXDIR", "UCSYDIR", "VIEWCTR", "VIEWSIZE", "SCREENSIZE",
            "OSMODE", "VTENABLE", "USERS5", "LOGFILEMODE", "LOGFILENAME"
        };

        private static readonly HashSet<string> AllowedSetVars = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            "OSMODE", "VTENABLE", "USERS5", "LOGFILEMODE"
        };

        private static readonly HashSet<string> AllowedWritableProps = new HashSet<string>(StringComparer.Ordinal)
        {
            "Layer", "Color", "WinSill", "TextHeight", "Label", "Deep", "Elevation", "Thickness",
            "SlopeAngle", "ConstantWidth", "TextString", "Rotation", "Name", "Radius", "Text", "Closed",
            "LeftWidth", "RightWidth", "Width", "Height",
            "StairHeight", "StepNum", "StepTotalNum", "StepWidth", "StairWidth", "StairWidth2"
        };

        private static readonly HashSet<string> AllowedCommands = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            "TGWall", "TSlab", "TRStair", "TLStair", "TSlopeRoof", "TOpening", "TGColumn",
            "TMirWinIO", "TMirWinLR", "TDim3", "TDimWall", "TDimMP", "TMergeDim",
            "TDimAng", "TDimArc", "TDimRad", "TDimDia", "TSpArea", "TSpOutline",
            "TWall2Axis", "TWallThick", "TChHeight", "TAddInsulate", "TChWinLab", "TNorthThumb",
            "TSection", "TLeader", "TIndexDim", "TSectIndex", "TPointIndex", "TArrow",
            "TSymbCut", "TOutlna", "TBalcony", "TFireZoneCreate", "TGirder", "TAlignColu",
            "TPolyColu", "TGroupOpening", "TCuspRoof", "TSectionAll", "TFixWallEx", "TSlopeRoof2",
            "TIndexPtr", "TAddLeaderPt", "TSlabAlignRoof", "TRectAxis", "TSingleAxis", "TMultAxisDim", "TMElev",
        };


        internal static JObject State()
        {
            var doc = AcApp.DocumentManager.MdiActiveDocument;
            if (doc == null)
            {
                return new JObject
                {
                    ["hasDocument"] = false,
                    ["documentCount"] = AcApp.DocumentManager.Count
                };
            }
            int dbmod = Convert.ToInt32(AcApp.GetSystemVariable("DBMOD"));
            return new JObject
            {
                ["hasDocument"] = true,
                ["documentCount"] = AcApp.DocumentManager.Count,
                ["fullPath"] = doc.Name,
                ["isReadOnly"] = doc.IsReadOnly,
                ["saved"] = dbmod == 0,
                ["dbmod"] = dbmod,
                ["documentId"] = doc.Database.UnmanagedObject.ToInt64().ToString("X"),
                ["cmdactive"] = Convert.ToInt32(AcApp.GetSystemVariable("CMDACTIVE")),
                ["tilemode"] = Convert.ToInt32(AcApp.GetSystemVariable("TILEMODE")),
                ["cvport"] = Convert.ToInt32(AcApp.GetSystemVariable("CVPORT")),
                ["osmode"] = Convert.ToInt32(AcApp.GetSystemVariable("OSMODE")),
                ["vtenable"] = Convert.ToInt32(AcApp.GetSystemVariable("VTENABLE")),
                ["users5"] = Convert.ToString(AcApp.GetSystemVariable("USERS5")) ?? "",
                ["ucsorg"] = PointToken(AcApp.GetSystemVariable("UCSORG")),
                ["ucsxdir"] = PointToken(AcApp.GetSystemVariable("UCSXDIR")),
                ["ucsydir"] = PointToken(AcApp.GetSystemVariable("UCSYDIR")),
                ["viewctr"] = PointToken(AcApp.GetSystemVariable("VIEWCTR")),
                ["viewsize"] = Convert.ToDouble(AcApp.GetSystemVariable("VIEWSIZE"))
            };
        }

        internal static JObject Entities(Document doc, JObject p)
        {
            bool includeDxf = (bool?)p["includeDxf"] ?? false;
            var rows = new JArray();
            var db = doc.Database;
            using (var tr = db.TransactionManager.StartOpenCloseTransaction())
            {
                var ms = (BlockTableRecord)tr.GetObject(SymbolUtilityServices.GetBlockModelSpaceId(db), OpenMode.ForRead);
                foreach (ObjectId id in ms)
                {
                    if (id.IsErased) continue;
                    if (tr.GetObject(id, OpenMode.ForRead) is Entity e)
                        rows.Add(DxfReader.Describe(e, tr, includeDxf));
                }
            }
            return new JObject
            {
                ["path"] = doc.Name,
                ["documentId"] = db.UnmanagedObject.ToInt64().ToString("X"),
                ["entities"] = rows
            };
        }

        internal static JObject EntityGet(Document doc, JObject p)
        {
            bool includeDxf = (bool?)p["includeDxf"] ?? true;
            var handleList = new List<string>();
            if (p["handle"] is JValue hv && hv.Type == JTokenType.String)
                handleList.Add((string)hv);
            else if (p["handles"] is JArray ha)
                foreach (var item in ha) handleList.Add((string)item);
            if (handleList.Count == 0 || handleList.Count > 200)
                throw new BridgeFault("INVALID_PARAMS", "Provide 1..200 handles.");

            var db = doc.Database;
            var rows = new JArray();
            using (var tr = db.TransactionManager.StartOpenCloseTransaction())
            {
                var msId = SymbolUtilityServices.GetBlockModelSpaceId(db);
                foreach (var raw in handleList)
                {
                    if (string.IsNullOrWhiteSpace(raw) || !long.TryParse(raw, NumberStyles.AllowHexSpecifier, CultureInfo.InvariantCulture, out long hval) || hval <= 0)
                        throw new BridgeFault("INVALID_PARAMS", "Invalid hex handle: " + raw);
                    if (!db.TryGetObjectId(new Handle(hval), out var id) || id.IsErased)
                        throw new BridgeFault("ENTITY_NOT_FOUND", "Handle not found: " + raw);
                    if (!(tr.GetObject(id, OpenMode.ForRead) is Entity e) || e.OwnerId != msId)
                        throw new BridgeFault("ENTITY_OUTSIDE_MODELSPACE", "Entity not in ModelSpace: " + raw);
                    rows.Add(DxfReader.Describe(e, tr, includeDxf));
                }
            }
            return new JObject
            {
                ["path"] = doc.Name,
                ["documentId"] = db.UnmanagedObject.ToInt64().ToString("X"),
                ["entities"] = rows
            };
        }

        internal static JObject GetVar(JObject p)
        {
            string name = RequiredString(p, "name");
            if (!AllowedGetVars.Contains(name))
                throw new BridgeFault("VAR_NOT_ALLOWED", "Variable not in read allowlist: " + name);
            object val = AcApp.GetSystemVariable(name);
            return new JObject
            {
                ["name"] = name,
                ["value"] = ToJsonValue(val)
            };
        }

        internal static JObject SetVar(JObject p)
        {
            string name = RequiredString(p, "name");
            if (!AllowedSetVars.Contains(name))
                throw new BridgeFault("VAR_NOT_ALLOWED", "Variable not in write allowlist: " + name);
            var token = p["value"] ?? throw new BridgeFault("INVALID_PARAMS", "value is required.");
            object val = token.Type == JTokenType.Integer ? (object)(int)token
                       : token.Type == JTokenType.Float ? (double)token
                       : Convert.ToString(token);
            AcApp.SetSystemVariable(name, val);
            return new JObject { ["name"] = name, ["value"] = ToJsonValue(AcApp.GetSystemVariable(name)) };
        }

        internal static JObject ZoomWindow(Document doc, JObject p)
        {
            var lo = RequirePoint2(p, "min");
            var hi = RequirePoint2(p, "max");
            double minX = Math.Min(lo[0], hi[0]), maxX = Math.Max(lo[0], hi[0]);
            double minY = Math.Min(lo[1], hi[1]), maxY = Math.Max(lo[1], hi[1]);
            double w = Math.Max(1.0, maxX - minX);
            double h = Math.Max(1.0, maxY - minY);

            var ed = doc.Editor;
            using (var view = ed.GetCurrentView())
            {
                view.CenterPoint = new Point2d((minX + maxX) / 2.0, (minY + maxY) / 2.0);
                view.Width = w;
                view.Height = h;
                ed.SetCurrentView(view);
            }
            ed.UpdateScreen();
            return new JObject
            {
                ["viewctr"] = PointToken(AcApp.GetSystemVariable("VIEWCTR")),
                ["viewsize"] = Convert.ToDouble(AcApp.GetSystemVariable("VIEWSIZE"))
            };
        }

        internal static JObject AddText(Document doc, JObject p)
        {
            string text = RequiredString(p, "text");
            var pt = RequirePoint3(p, "point");
            double height = (double)(p["height"] ?? throw new BridgeFault("INVALID_PARAMS", "height required."));
            if (height <= 0) throw new BridgeFault("INVALID_PARAMS", "height must be positive.");

            var db = doc.Database;
            string handle;
            JObject desc;
            using (var tr = db.TransactionManager.StartTransaction())
            {
                var ms = (BlockTableRecord)tr.GetObject(SymbolUtilityServices.GetBlockModelSpaceId(db), OpenMode.ForWrite);
                var ent = new DBText { TextString = text, Position = new Point3d(pt[0], pt[1], pt[2]), Height = height };
                ms.AppendEntity(ent);
                tr.AddNewlyCreatedDBObject(ent, true);
                handle = ent.Handle.ToString().ToUpperInvariant();
                desc = DxfReader.Describe(ent, tr, includeDxf: false);
                tr.Commit();
            }
            return new JObject { ["handle"] = handle, ["entity"] = desc };
        }

        internal static JObject AddPolyline(Document doc, JObject p)
        {
            if (!(p["points"] is JArray pts) || pts.Count < 2 || pts.Count > 100)
                throw new BridgeFault("INVALID_PARAMS", "points requires 2..100 coordinates.");
            bool closed = (bool?)p["closed"] ?? false;

            var db = doc.Database;
            string handle;
            JObject desc;
            using (var tr = db.TransactionManager.StartTransaction())
            {
                var ms = (BlockTableRecord)tr.GetObject(SymbolUtilityServices.GetBlockModelSpaceId(db), OpenMode.ForWrite);
                var pl = new Polyline();
                for (int i = 0; i < pts.Count; i++)
                {
                    var item = pts[i] as JArray;
                    if (item == null || item.Count < 2) throw new BridgeFault("INVALID_PARAMS", "Each point requires [x,y].");
                    pl.AddVertexAt(i, new Point2d((double)item[0], (double)item[1]), 0, 0, 0);
                }
                pl.Closed = closed;
                ms.AppendEntity(pl);
                tr.AddNewlyCreatedDBObject(pl, true);
                handle = pl.Handle.ToString().ToUpperInvariant();
                desc = DxfReader.Describe(pl, tr, includeDxf: false);
                tr.Commit();
            }
            return new JObject { ["handle"] = handle, ["entity"] = desc };
        }

        internal static JObject SetPolylineClosed(Document doc, JObject p)
        {
            string raw = RequiredString(p, "handle");
            bool closed = (bool)(p["closed"] ?? throw new BridgeFault("INVALID_PARAMS", "closed is required."));
            if (!long.TryParse(raw, NumberStyles.AllowHexSpecifier, CultureInfo.InvariantCulture, out long hval) || hval <= 0)
                throw new BridgeFault("INVALID_PARAMS", "Invalid hex handle: " + raw);
            var db = doc.Database;
            using (var tr = db.TransactionManager.StartTransaction())
            {
                if (!db.TryGetObjectId(new Handle(hval), out var id) || id.IsErased)
                    throw new BridgeFault("ENTITY_NOT_FOUND", "Handle not found: " + raw);
                if (!(tr.GetObject(id, OpenMode.ForWrite) is Polyline pl))
                    throw new BridgeFault("INVALID_TYPE", "Target is not a Polyline: " + raw);
                pl.Closed = closed;
                tr.Commit();
            }
            return new JObject { ["handle"] = raw.ToUpperInvariant(), ["closed"] = closed };
        }

        internal static JObject SetProps(Document doc, JObject p)
        {
            string raw = RequiredString(p, "handle");
            if (!(p["props"] is JObject props) || props.Count == 0)
                throw new BridgeFault("INVALID_PARAMS", "props object required.");
            if (!long.TryParse(raw, NumberStyles.AllowHexSpecifier, CultureInfo.InvariantCulture, out long hval) || hval <= 0)
                throw new BridgeFault("INVALID_PARAMS", "Invalid hex handle: " + raw);
            foreach (var kv in props)
            {
                if (!AllowedWritableProps.Contains(kv.Key))
                    throw new BridgeFault("PROP_NOT_ALLOWED", "Writable property not allowlisted: " + kv.Key);
            }

            var db = doc.Database;
            var applied = new JObject();
            var refused = new JObject();
            JObject desc;
            using (var tr = db.TransactionManager.StartTransaction())
            {
                if (!db.TryGetObjectId(new Handle(hval), out var id) || id.IsErased)
                    throw new BridgeFault("ENTITY_NOT_FOUND", "Handle not found: " + raw);
                var ent = (Entity)tr.GetObject(id, OpenMode.ForWrite);
                if (ent.OwnerId != SymbolUtilityServices.GetBlockModelSpaceId(db))
                    throw new BridgeFault("ENTITY_OUTSIDE_MODELSPACE", "ModelSpace entity required.");
                object comObj = ent.AcadObject;
                if (comObj == null) throw new BridgeFault("NO_INPROC_COM", "Entity AcadObject is null.");
                var t = comObj.GetType();
                foreach (var kv in props)
                {
                    try
                    {
                        var current = t.InvokeMember(kv.Key, System.Reflection.BindingFlags.GetProperty, null, comObj, null);
                        object val = ConvertProperty(current, kv.Value);
                        if (kv.Key == "Color" && ((int)kv.Value < 0 || (int)kv.Value > 256))
                            throw new ArgumentOutOfRangeException("Color");
                        t.InvokeMember(kv.Key, System.Reflection.BindingFlags.SetProperty, null, comObj, new[] { val });
                        var back = t.InvokeMember(kv.Key, System.Reflection.BindingFlags.GetProperty, null, comObj, null);
                        applied[kv.Key] = ToJsonValue(back);
                    }
                    catch (System.Exception ex)
                    {
                        refused[kv.Key] = (ex.InnerException ?? ex).Message;
                    }
                }
                try { t.InvokeMember("Update", System.Reflection.BindingFlags.InvokeMethod, null, comObj, null); } catch { }
                desc = DxfReader.Describe(ent, tr, includeDxf: false);
                tr.Commit();
            }
            return new JObject
            {
                ["handle"] = raw.ToUpperInvariant(),
                ["applied"] = applied,
                ["refused"] = refused,
                ["entity"] = desc
            };
        }

        internal static JObject TransformEntity(Document doc, JObject p)
        {
            string raw = RequiredString(p, "handle");
            if (!long.TryParse(raw, NumberStyles.AllowHexSpecifier, CultureInfo.InvariantCulture, out long hval) || hval <= 0)
                throw new BridgeFault("INVALID_PARAMS", "Invalid hex handle: " + raw);
            var db = doc.Database;
            JObject desc;
            using (var tr = db.TransactionManager.StartTransaction())
            {
                if (!db.TryGetObjectId(new Handle(hval), out var id) || id.IsErased)
                    throw new BridgeFault("ENTITY_NOT_FOUND", "Handle not found: " + raw);
                var ent = (Entity)tr.GetObject(id, OpenMode.ForWrite);
                if (ent.OwnerId != SymbolUtilityServices.GetBlockModelSpaceId(db))
                    throw new BridgeFault("ENTITY_OUTSIDE_MODELSPACE", "ModelSpace entity required.");
                if (p["rotateDeg"] != null)
                {
                    double deg = (double)p["rotateDeg"];
                    var origin = p["origin"] != null ? RequirePoint3(p, "origin") : new[] { 0.0, 0.0, 0.0 };
                    ent.TransformBy(Matrix3d.Rotation(deg * Math.PI / 180.0, Vector3d.ZAxis, new Point3d(origin[0], origin[1], origin[2])));
                }
                if (p["moveFrom"] != null && p["moveTo"] != null)
                {
                    var from = RequirePoint3(p, "moveFrom");
                    var to = RequirePoint3(p, "moveTo");
                    ent.TransformBy(Matrix3d.Displacement(new Vector3d(to[0] - from[0], to[1] - from[1], to[2] - from[2])));
                }
                desc = DxfReader.Describe(ent, tr, includeDxf: false);
                tr.Commit();
            }
            return new JObject { ["handle"] = raw.ToUpperInvariant(), ["entity"] = desc };
        }

        internal static JObject CancelCommand()
        {
            var doc = AcApp.DocumentManager.MdiActiveDocument;
            if (doc == null) return new JObject { ["cancelled"] = false };
            doc.SendStringToExecute("\x03\x03", true, false, false);
            return new JObject { ["cancelled"] = true };
        }

        internal static bool IsAllowedCommand(string payload)
        {
            string trimmed = payload.TrimStart();
            bool mirror = System.Text.RegularExpressions.Regex.IsMatch(trimmed,
                @"\A\(progn \(command ""TMirWin(?:IO|LR)"" \(handent ""[A-F0-9]+""\) """"\) \(princ\)\)\r?\n(?:\(setvar ""USERS5"" ""[0-9a-f-]{36}""\)\r?\n)?\z");
            const string endMarker = @"\r?\n(?:\(setvar ""USERS5"" ""[0-9a-f-]{36}""\)\r?\n)?\z";
            // Only permit the generated selection and its immediate consumer, or two numeric corner points.
            if (System.Text.RegularExpressions.Regex.IsMatch(trimmed,
                @"\A\(progn \(setq _ss \(ssadd\)\)(?: \(ssadd \(handent ""[A-F0-9]+""\) _ss\))+ \(sssetfirst nil _ss\) \(princ\)\)\r?\nTWall2Axis" + endMarker)
                || System.Text.RegularExpressions.Regex.IsMatch(trimmed,
                @"\A\(progn \(command ""TFixWallEx""(?: \(list -?\d+\.\d+ -?\d+\.\d+ 0\.0\)){2} """"\) \(princ\)\)" + endMarker))
                return true;
            if (mirror || trimmed.TrimEnd() == "\x03" || trimmed.TrimEnd() == "\x03\x03") return true;
            if (trimmed.StartsWith("(", StringComparison.Ordinal))
            {
                return System.Text.RegularExpressions.Regex.IsMatch(trimmed,
                    @"\A(?:\(princ\)|\(setvar ""(?:OSMODE|VTENABLE)"" \d+\)|\(setvar ""USERS5"" ""[0-9a-f-]{36}""\)" +
                    @"|\(setvar ""USERS5"" \(strcat ""SS:"" \(vl-princ-to-string \(getvar ""SCREENSIZE""\)\)\)\)" +
                    @"|\(progn \(command ""_\.MOVE"" \(handent ""[0-9A-Fa-f]+""\) """"(?: ""_non"" \(list -?\d+\.\d+ -?\d+\.\d+ 0\.0\)){2}\) \(princ\)\))" + endMarker);
            }
            int end = 0;
            while (end < trimmed.Length && !char.IsWhiteSpace(trimmed[end])) end++;
            string head = trimmed.Substring(0, end);
            if (!AllowedCommands.Contains(head)) return false;

            // Never accept another command or an arbitrary expression after a valid head.
            var tail = System.Text.RegularExpressions.Regex.Replace(trimmed.Substring(end),
                @"\r?\n\(setvar ""USERS5"" ""[0-9a-f-]{36}""\)\r?\n\z", "");
            var tokens = tail.Split(new[] { '\r', '\n' }, StringSplitOptions.RemoveEmptyEntries);
            bool label = head.Equals("TChWinLab", StringComparison.OrdinalIgnoreCase)
                || head.Equals("TGroupOpening", StringComparison.OrdinalIgnoreCase);
            for (int i = 0; i < tokens.Length; i++)
            {
                string token = tokens[i].Trim();
                if (label && i == tokens.Length - 1 &&
                    System.Text.RegularExpressions.Regex.IsMatch(token, @"\A[^\s""();\\\x00-\x1f\x7f]{1,64}\z")) continue;
                if (!System.Text.RegularExpressions.Regex.IsMatch(token,
                    @"\A(?:[TYNEI]|\(handent ""[A-Fa-f0-9]+""\)|[+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?(?:,[+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?){0,2})\z")) return false;
            }
            return true;
        }

        internal static JObject SendCommand(JObject p)
        {
            string payload = RequiredString(p, "payload");
            if (!IsAllowedCommand(payload))
                throw new BridgeFault("COMMAND_NOT_ALLOWED", "Payload does not start with an allowlisted command.");

            var doc = AcApp.DocumentManager.MdiActiveDocument;
            if (doc == null) throw new BridgeFault("NO_DOCUMENT", "No active AutoCAD drawing.");
            if (p["expectedDocumentId"] != null && (string)p["expectedDocumentId"] != doc.Database.UnmanagedObject.ToInt64().ToString("X"))
                throw new BridgeFault("DOCUMENT_MISMATCH", "Active database changed.");
            doc.SendStringToExecute(payload, true, false, false);
            return new JObject { ["sent"] = true };
        }

        internal static JObject DocNew(JObject p)
        {
            string targetPath = Path.GetFullPath(RequiredString(p, "path"));
            string template = Path.GetFullPath(RequiredString(p, "template"));
            if (!File.Exists(template)) throw new BridgeFault("TEMPLATE_NOT_FOUND", "Template DWT not found: " + template);
            if (File.Exists(targetPath)) throw new BridgeFault("FILE_EXISTS", "Refusing to overwrite existing DWG: " + targetPath);
            Directory.CreateDirectory(Path.GetDirectoryName(targetPath));

            var docs = AcApp.DocumentManager;
            var created = DocumentCollectionExtension.Add(docs, template);
            using (created.LockDocument())
            {
                created.Database.SaveAs(targetPath, true, DwgVersion.Current, created.Database.SecurityParameters);
            }
            DocumentExtension.CloseAndDiscard(created);
            var opened = DocumentCollectionExtension.Open(docs, targetPath, false);
            docs.MdiActiveDocument = opened;
            return new JObject
            {
                ["path"] = opened.Name,
                ["documentId"] = opened.Database.UnmanagedObject.ToInt64().ToString("X")
            };
        }

        internal static JObject DocSave(Document doc)
        {
            string path = doc.Name;
            doc.Database.SaveAs(path, true, DwgVersion.Current, doc.Database.SecurityParameters);
            return new JObject { ["path"] = path, ["saved"] = true };
        }

        internal static JObject DocClose(JObject p)
        {
            string expectedPath = Path.GetFullPath(RequiredString(p, "path"));
            var doc = AcApp.DocumentManager.MdiActiveDocument;
            if (doc == null) throw new BridgeFault("NO_DOCUMENT", "No active AutoCAD drawing.");
            if (!string.Equals(Path.GetFullPath(doc.Name), expectedPath, StringComparison.OrdinalIgnoreCase))
                throw new BridgeFault("DOCUMENT_MISMATCH", "Active drawing differs from requested close target.");
            int dbmod = Convert.ToInt32(AcApp.GetSystemVariable("DBMOD"));
            if (dbmod != 0)
                throw new BridgeFault("UNSAVED_CHANGES", "Owned drawing has unsaved changes; refusing to close.");
            DocumentExtension.CloseAndDiscard(doc);
            return new JObject { ["closed"] = true, ["path"] = expectedPath };
        }

        internal static JObject DocReopen(JObject p)
        {
            string expectedPath = Path.GetFullPath(RequiredString(p, "path"));
            var docs = AcApp.DocumentManager;
            var doc = docs.MdiActiveDocument;
            if (doc == null) throw new BridgeFault("NO_DOCUMENT", "No active AutoCAD drawing.");
            if (!string.Equals(Path.GetFullPath(doc.Name), expectedPath, StringComparison.OrdinalIgnoreCase))
                throw new BridgeFault("DOCUMENT_MISMATCH", "Active drawing differs from requested reopen target.");
            using (doc.LockDocument())
            {
                doc.Database.SaveAs(expectedPath, true, DwgVersion.Current, doc.Database.SecurityParameters);
            }
            DocumentExtension.CloseAndDiscard(doc);
            var reopened = DocumentCollectionExtension.Open(docs, expectedPath, false);
            docs.MdiActiveDocument = reopened;
            using (reopened.LockDocument())
            {
                return Entities(reopened, new JObject { ["includeDxf"] = false });
            }
        }

        internal static JObject DocReadback(JObject p)
        {
            string path = Path.GetFullPath(RequiredString(p, "path"));
            if (!File.Exists(path)) throw new BridgeFault("FILE_NOT_FOUND", "DWG does not exist: " + path);
            EnsureNotOpenInMdi(path, "readback");

            if (!(p["handles"] is JArray ha) || ha.Count < 1 || ha.Count > 100)
                throw new BridgeFault("INVALID_PARAMS", "Readback requires 1..100 handles.");
            bool includeDxf = (bool?)p["includeDxf"] ?? false;

            var descriptions = new JArray();
            var handlesOut = new JArray();
            using (var db = new Database(false, true))
            {
                db.ReadDwgFile(path, FileOpenMode.OpenForReadAndAllShare, true, "");
                using (var tr = db.TransactionManager.StartOpenCloseTransaction())
                {
                    var msId = SymbolUtilityServices.GetBlockModelSpaceId(db);
                    foreach (var token in ha)
                    {
                        string raw = (string)token;
                        if (!long.TryParse(raw, NumberStyles.AllowHexSpecifier, CultureInfo.InvariantCulture, out long hval) || hval <= 0)
                            throw new BridgeFault("INVALID_PARAMS", "Invalid hex handle: " + raw);
                        if (!db.TryGetObjectId(new Handle(hval), out var id) || id.IsErased)
                            throw new BridgeFault("ENTITY_NOT_FOUND", "Requested handle not present: " + raw);
                        if (!(tr.GetObject(id, OpenMode.ForRead) is Entity e) || e.OwnerId != msId)
                            throw new BridgeFault("ENTITY_OUTSIDE_MODELSPACE", "Requested handle not in ModelSpace: " + raw);
                        var d = DxfReader.Describe(e, tr, includeDxf);
                        d["document_id"] = JValue.CreateNull();
                        descriptions.Add(d);
                        handlesOut.Add(d["handle"]);
                    }
                }
            }
            return new JObject { ["path"] = path, ["handles"] = handlesOut, ["entities"] = descriptions };
        }

        internal static JObject DocList(JObject p)
        {
            string path = Path.GetFullPath(RequiredString(p, "path"));
            if (!File.Exists(path)) throw new BridgeFault("FILE_NOT_FOUND", "DWG does not exist: " + path);
            EnsureNotOpenInMdi(path, "document.list");

            int limit = (int?)p["limit"] ?? 100;
            if (limit < 1 || limit > 100) throw new BridgeFault("INVALID_PARAMS", "limit must be 1..100.");
            string afterHex = (string)p["after_handle"];
            long? cursor = null;
            if (!string.IsNullOrEmpty(afterHex))
            {
                if (!long.TryParse(afterHex, NumberStyles.AllowHexSpecifier, CultureInfo.InvariantCulture, out long cv))
                    throw new BridgeFault("INVALID_PARAMS", "Invalid after_handle.");
                cursor = cv;
            }

            var descriptions = new JArray();
            int totalMatched;
            string nextAfter = null;
            using (var db = new Database(false, true))
            {
                db.ReadDwgFile(path, FileOpenMode.OpenForReadAndAllShare, true, "");
                using (var tr = db.TransactionManager.StartOpenCloseTransaction())
                {
                    var ms = (BlockTableRecord)tr.GetObject(SymbolUtilityServices.GetBlockModelSpaceId(db), OpenMode.ForRead);
                    var rows = new List<(long Val, string Hex, ObjectId Id)>();
                    foreach (ObjectId id in ms)
                    {
                        if (id.IsErased) continue;
                        if (tr.GetObject(id, OpenMode.ForRead) is Entity e)
                            rows.Add((e.Handle.Value, e.Handle.ToString().ToUpperInvariant(), id));
                    }
                    totalMatched = rows.Count;
                    rows.Sort((a, b) => a.Val.CompareTo(b.Val));
                    var filtered = cursor.HasValue ? rows.Where(r => r.Val > cursor.Value).ToList() : rows;
                    var page = filtered.Take(limit).ToList();
                    if (filtered.Count > limit && page.Count > 0)
                        nextAfter = page[page.Count - 1].Hex;
                    foreach (var row in page)
                    {
                        var e = (Entity)tr.GetObject(row.Id, OpenMode.ForRead);
                        var d = DxfReader.Describe(e, tr, includeDxf: false);
                        d["document_id"] = JValue.CreateNull();
                        descriptions.Add(d);
                    }
                }
            }
            return new JObject
            {
                ["path"] = path,
                ["entities"] = descriptions,
                ["matched_count"] = totalMatched,
                ["next_after_handle"] = nextAfter != null ? new JValue(nextAfter) : JValue.CreateNull()
            };
        }

        private static void EnsureNotOpenInMdi(string path, string label)
        {
            foreach (Document d in AcApp.DocumentManager)
            {
                string existing;
                try { existing = Path.GetFullPath(d.Name); }
                catch { continue; }
                if (string.Equals(existing, path, StringComparison.OrdinalIgnoreCase))
                    throw new BridgeFault("TARGET_ALREADY_OPEN", "Target drawing is already open; " + label + " will not take over an existing document.");
            }
        }

        private static string RequiredString(JObject p, string name)
        {
            if (p[name]?.Type != JTokenType.String || string.IsNullOrWhiteSpace((string)p[name]))
                throw new BridgeFault("INVALID_PARAMS", name + " is required.");
            return (string)p[name];
        }

        private static double[] RequirePoint2(JObject p, string name)
        {
            if (!(p[name] is JArray a) || a.Count < 2)
                throw new BridgeFault("INVALID_PARAMS", name + " must be [x,y].");
            return new[] { (double)a[0], (double)a[1] };
        }

        private static double[] RequirePoint3(JObject p, string name)
        {
            if (!(p[name] is JArray a) || a.Count < 2)
                throw new BridgeFault("INVALID_PARAMS", name + " must be [x,y(,z)].");
            return new[] { (double)a[0], (double)a[1], a.Count >= 3 ? (double)a[2] : 0.0 };
        }

        private static JToken PointToken(object v)
        {
            if (v is Point3d p3) return new JArray(p3.X, p3.Y, p3.Z);
            if (v is Point2d p2) return new JArray(p2.X, p2.Y);
            if (v is Vector3d v3) return new JArray(v3.X, v3.Y, v3.Z);
            return JValue.CreateNull();
        }

        private static JToken ToJsonValue(object v)
        {
            if (v == null) return JValue.CreateNull();
            if (v is Point3d || v is Point2d || v is Vector3d) return PointToken(v);
            if (v is short s) return new JValue((int)s);
            if (v is int i) return new JValue(i);
            if (v is long l) return new JValue(l);
            if (v is double d) return new JValue(d);
            if (v is float f) return new JValue((double)f);
            return new JValue(Convert.ToString(v));
        }
    }
}
