using System;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Threading;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;

namespace TzBridge
{
    public sealed class RpcServer
    {
        public volatile bool Running;
        public string InstanceId { get; private set; }
        private TcpListener listener;
        private readonly SemaphoreSlim slots = new SemaphoreSlim(8);

        public void Start()
        {
            if (Running) return;
            var next = new TcpListener(IPAddress.Loopback, Host.Port);
            try { next.Start(16); }
            catch (SocketException ex)
            {
                throw new BridgeFault("PORT_UNAVAILABLE", "Port " + Host.Port + " unavailable: " + ex.SocketErrorCode);
            }
            listener = next;
            InstanceId = Guid.NewGuid().ToString("N");
            Running = true;
            try
            {
                var ep = Host.Hello();
                ep["startedAtUtc"] = DateTime.UtcNow.ToString("o");
                string path = Path.Combine(Host.Runtime, "bridge_endpoint.json");
                string tmp = path + ".tmp";
                File.WriteAllText(tmp, ep.ToString(Formatting.Indented), new UTF8Encoding(false));
                if (File.Exists(path)) File.Delete(path);
                File.Move(tmp, path);
                new Thread(() => Accept(next)) { IsBackground = true, Name = "TzBridge-listener" }.Start();
                Host.Log("Started instance " + InstanceId + " on 127.0.0.1:" + Host.Port);
            }
            catch
            {
                Running = false;
                next.Stop();
                throw;
            }
        }

        public void Stop()
        {
            Running = false;
            try { listener?.Stop(); } catch (SocketException) { }
            if (Host.Root != null)
            {
                var path = Path.Combine(Host.Runtime, "bridge_endpoint.json");
                try
                {
                    if (File.Exists(path) && (string)JObject.Parse(File.ReadAllText(path))["instanceId"] == InstanceId)
                        File.Delete(path);
                }
                catch { }
            }
            Host.Log("Stopped instance " + InstanceId);
        }

        private void Accept(TcpListener owner)
        {
            while (Running && ReferenceEquals(listener, owner))
            {
                try
                {
                    var client = owner.AcceptTcpClient();
                    if (!slots.Wait(0)) { client.Dispose(); continue; }
                    var acceptedInstance = InstanceId;
                    ThreadPool.QueueUserWorkItem(_ =>
                    {
                        try { Handle(client, acceptedInstance); }
                        finally { slots.Release(); }
                    });
                }
                catch (SocketException) { break; }
                catch (ObjectDisposedException) { break; }
            }
        }

        private void Handle(TcpClient client, string acceptedInstance)
        {
            using (client)
            {
                client.ReceiveTimeout = 10000;
                client.SendTimeout = 10000;
                JToken id = null;
                try
                {
                    var stream = client.GetStream();
                    using (var data = new MemoryStream())
                    {
                        var buffer = new byte[4096];
                        bool ended = false;
                        while (!ended)
                        {
                            int count = stream.Read(buffer, 0, buffer.Length);
                            if (count == 0) throw new BridgeFault("INVALID_REQUEST", "Empty request.");
                            int end = Array.IndexOf(buffer, (byte)10, 0, count);
                            int used = end < 0 ? count : end;
                            data.Write(buffer, 0, used);
                            if (data.Length > 262144) throw new BridgeFault("REQUEST_TOO_LARGE", "Request exceeds 256 KiB.");
                            if (end >= 0) ended = true;
                        }
                        var req = JObject.Parse(new UTF8Encoding(false, true).GetString(data.ToArray()));
                        id = req["id"];
                        if ((string)req["jsonrpc"] != "2.0" || id?.Type != JTokenType.String || !(req["params"] is JObject p))
                            throw new BridgeFault("INVALID_REQUEST", "Expected JSON-RPC 2.0 with string id and object params.");
                        string method = (string)req["method"];
                        object result = Dispatch(method, p, acceptedInstance);
                        Send(stream, new JObject
                        {
                            ["jsonrpc"] = "2.0",
                            ["id"] = id.DeepClone(),
                            ["result"] = JToken.FromObject(result)
                        });
                    }
                }
                catch (System.Exception ex)
                {
                    var fault = ex as BridgeFault;
                    string kind = fault?.Kind ?? (ex is JsonException ? "INVALID_REQUEST" : "NATIVE_ERROR");
                    Host.Log("RPC error " + kind + ": " + ex.Message);
                    try
                    {
                        Send(client.GetStream(), new JObject
                        {
                            ["jsonrpc"] = "2.0",
                            ["id"] = id?.DeepClone(),
                            ["error"] = new JObject
                            {
                                ["code"] = kind == "METHOD_NOT_ALLOWED" ? -32601 : -32000,
                                ["message"] = ex.Message,
                                ["data"] = new JObject { ["kind"] = kind }
                            }
                        });
                    }
                    catch { }
                }
            }
        }

        private static Autodesk.AutoCAD.ApplicationServices.Document CheckedDocument(
            Autodesk.AutoCAD.ApplicationServices.Document doc, JObject p)
        {
            if (doc == null) throw new BridgeFault("NO_DOCUMENT", "No active drawing.");
            if (p["expectedDocumentId"] != null && (string)p["expectedDocumentId"] != doc.Database.UnmanagedObject.ToInt64().ToString("X"))
                throw new BridgeFault("DOCUMENT_MISMATCH", "Active database changed.");
            return doc;
        }

        private object Dispatch(string method, JObject p, string acceptedInstance)
        {
            if (method == "hello")
                return Host.Queue.InvokeApp(() => Host.Hello(), 15000);
            if (!Running || acceptedInstance != InstanceId)
                throw new BridgeFault("INSTANCE_MISMATCH", "Bridge restarted.");
            switch (method)
            {
                case "state":
                    return Host.Queue.InvokeApp(() => CadActions.State());
                case "entities":
                    return Host.Queue.InvokeDoc(doc => CadActions.Entities(CheckedDocument(doc, p), p));
                case "entity_get":
                    return Host.Queue.InvokeDoc(doc => CadActions.EntityGet(CheckedDocument(doc, p), p));
                case "get_var":
                    return Host.Queue.InvokeApp(() =>
                    {
                        if (p["expectedDocumentId"] != null)
                            CheckedDocument(Autodesk.AutoCAD.ApplicationServices.Application.DocumentManager.MdiActiveDocument, p);
                        return CadActions.GetVar(p);
                    });
                case "set_var":
                    return Host.Queue.InvokeApp(() =>
                    {
                        if (p["expectedDocumentId"] != null)
                            CheckedDocument(Autodesk.AutoCAD.ApplicationServices.Application.DocumentManager.MdiActiveDocument, p);
                        return CadActions.SetVar(p);
                    });
                case "zoom_window":
                    return Host.Queue.InvokeDoc(doc => CadActions.ZoomWindow(doc, p));
                case "add_text":
                    return Host.Queue.InvokeDoc(doc => CadActions.AddText(doc, p));
                case "add_polyline":
                    return Host.Queue.InvokeDoc(doc => CadActions.AddPolyline(doc, p));
                case "set_polyline_closed":
                    return Host.Queue.InvokeDoc(doc => CadActions.SetPolylineClosed(CheckedDocument(doc, p), p));
                case "set_props":
                    return Host.Queue.InvokeDoc(doc => CadActions.SetProps(CheckedDocument(doc, p), p));
                case "transform_entity":
                    return Host.Queue.InvokeDoc(doc => CadActions.TransformEntity(CheckedDocument(doc, p), p));
                case "entity_action":
                case "add_geometry":
                case "add_mtext":
                case "add_dimension":
                case "hatch_action":
                case "layer_action":
                case "block_action":
                    return Host.Queue.InvokeDoc(doc => CadActions.Batch(CheckedDocument(doc, p), method, p));
                case "cancel_command":
                    return Host.Queue.InvokeApp(() => CadActions.CancelCommand());
                case "post_command":
                case "send_command":
                    return Host.Queue.InvokeApp(() => CadActions.SendCommand(p));
                case "doc_new":
                    return Host.Queue.InvokeApp(() => CadActions.DocNew(p), 45000);
                case "doc_save":
                    return Host.Queue.InvokeDoc(doc => CadActions.DocSave(doc), 45000);
                case "doc_close":
                    return Host.Queue.InvokeApp(() => CadActions.DocClose(p), 30000);
                case "doc_reopen":
                    return Host.Queue.InvokeApp(() => CadActions.DocReopen(p), 45000);
                case "doc_readback":
                    return Host.Queue.InvokeApp(() => CadActions.DocReadback(p), 30000);
                case "doc_list":
                    return Host.Queue.InvokeApp(() => CadActions.DocList(p), 30000);
                case "plot_sheet_pdf":
                    return Host.Queue.InvokeApp(() => CadActions.PlotSheetPdf(p), 90000);
                default:
                    throw new BridgeFault("METHOD_NOT_ALLOWED", "Unsupported method: " + method);
            }
        }

        private static void Send(NetworkStream stream, JObject response)
        {
            byte[] bytes = Encoding.UTF8.GetBytes(response.ToString(Formatting.None) + "\n");
            if (bytes.Length > 16777216) throw new BridgeFault("RESPONSE_TOO_LARGE", "Response exceeds 16 MiB.");
            stream.Write(bytes, 0, bytes.Length);
        }
    }
}
