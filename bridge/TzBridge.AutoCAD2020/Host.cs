using System;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Reflection;
using Autodesk.AutoCAD.ApplicationServices;
using Autodesk.AutoCAD.Runtime;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using AcApp = Autodesk.AutoCAD.ApplicationServices.Core.Application;

[assembly: ExtensionApplication(typeof(TzBridge.Host))]
[assembly: CommandClass(typeof(TzBridge.Host))]

namespace TzBridge
{
    public sealed class BridgeFault : System.Exception
    {
        public string Kind { get; }
        public BridgeFault(string kind, string message) : base(message) { Kind = kind; }
    }

    public sealed class Host : IExtensionApplication
    {
        public const string BridgeName = "tzbridge-autocad2020";
        public const string Version = "0.2.0";
        public static string Root { get; private set; }
        public static int Port { get; private set; } = 8210;
        public static readonly RpcServer Server = new RpcServer();
        public static readonly MainThreadQueue Queue = new MainThreadQueue();
        public static string Runtime => Path.Combine(Root, "runtime");

        public void Initialize()
        {
            try
            {
                Root = Path.GetFullPath(Path.Combine(Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location), ".."));
                var cfgPath = Path.Combine(Root, "local.config.json");
                if (File.Exists(cfgPath))
                {
                    var cfg = JObject.Parse(File.ReadAllText(cfgPath));
                    if (cfg["bridge_port"] != null)
                        Port = (int)cfg["bridge_port"];
                }
                if (Port < 8210 || Port > 8229)
                    throw new BridgeFault("CONFIG_INVALID", "bridge_port must be in 8210-8229 (kept separate from CAD MCP 8200).");
                Directory.CreateDirectory(Runtime);
                StartService();
                Say("Loaded " + BridgeName + " " + Version + " on 127.0.0.1:" + Port + " (" + Root + ")");
            }
            catch (System.Exception ex)
            {
                Say("Load failed: " + ex.Message);
            }
        }

        public void Terminate() { Stop(); }

        [CommandMethod("TZBRIDGE_START", CommandFlags.Session)]
        public void Start()
        {
            try
            {
                if (Root == null) throw new BridgeFault("NOT_INITIALIZED", "NETLOAD TzBridgeAutoCAD2020.dll first.");
                if (Server.Running) { Say("Already running on 127.0.0.1:" + Port); return; }
                StartService();
                Say("RUNNING on 127.0.0.1:" + Port);
            }
            catch (System.Exception ex) { Say("Start failed: " + ex.Message); }
        }

        [CommandMethod("TZBRIDGE_STOP", CommandFlags.Session)]
        public void Stop()
        {
            Server.Stop();
            Queue.Stop();
            Say("STOPPED; assembly stays loaded until AutoCAD exits.");
        }

        [CommandMethod("TZBRIDGE_STATUS", CommandFlags.Session)]
        public void Status()
        {
            Say(Hello().ToString(Formatting.None));
        }

        private static void StartService()
        {
            Queue.Start();
            try { Server.Start(); }
            catch { Queue.Stop(); throw; }
        }

        internal static JObject Hello()
        {
            string[] arx;
            try
            {
                arx = SystemObjects.DynamicLinker.GetLoadedModules().Cast<string>().ToArray();
            }
            catch
            {
                arx = Array.Empty<string>();
            }
            bool tzLoaded = arx.Any(x => x != null && x.IndexOf("tch", StringComparison.OrdinalIgnoreCase) >= 0);
            int docCount = 0;
            string activeDoc = null;
            long hwnd = 0;
            string acadVer = "";
            try
            {
                docCount = AcApp.DocumentManager.Count;
                activeDoc = AcApp.DocumentManager.MdiActiveDocument?.Name;
                hwnd = AcApp.MainWindow.Handle.ToInt64();
                acadVer = Convert.ToString(AcApp.GetSystemVariable("ACADVER")) ?? "";
            }
            catch { /* Partial shutdown or no main window. */ }

            return new JObject
            {
                ["bridge"] = BridgeName,
                ["version"] = Version,
                ["protocolVersion"] = 1,
                ["instanceId"] = Server.InstanceId,
                ["port"] = Port,
                ["pid"] = Process.GetCurrentProcess().Id,
                ["hwnd"] = hwnd,
                ["running"] = Server.Running,
                ["queueReady"] = Queue.Ready,
                ["acadVersion"] = acadVer,
                ["tianzhengLoaded"] = tzLoaded,
                ["arx"] = new JArray(arx),
                ["documentCount"] = docCount,
                ["activeDocument"] = activeDoc
            };
        }

        internal static void Say(string message)
        {
            try { AcApp.DocumentManager.MdiActiveDocument?.Editor.WriteMessage("\n[TZBRIDGE] " + message + "\n"); }
            catch { }
        }

        internal static void Log(string message)
        {
            if (Root == null) return;
            try
            {
                lock (Server)
                    File.AppendAllText(Path.Combine(Runtime, "tzbridge.log"),
                        DateTime.UtcNow.ToString("o") + " " + message + Environment.NewLine);
            }
            catch { }
        }
    }
}
