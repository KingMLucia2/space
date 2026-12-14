// UDI-1 调试台：通过串口操作台架固件 udi1_bench（115200 8N1）。
// 编译：C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe /nologo /target:winexe /codepage:65001
//       /r:System.Windows.Forms.dll /r:System.Drawing.dll /r:System.Management.dll /out:UDI1调试台.exe UDI1Console.cs
using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.IO.Ports;
using System.Management;
using System.Text;
using System.Text.RegularExpressions;
using System.Windows.Forms;

namespace Udi1Console
{
    static class Program
    {
        [STAThread]
        static void Main()
        {
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            Application.Run(new MainForm());
        }
    }

    class PortItem
    {
        public string Name;
        public string Desc;
        public override string ToString()
        {
            return string.IsNullOrEmpty(Desc) ? Name : Name + "  " + Desc;
        }
    }

    // 行程示意条：两头硬挡、三个工位、当前位置
    class TravelBar : Control
    {
        public int EndA = -1, EndB = -1, Lock = -1, Ready = -1, Open = -1, Current = -1;

        public TravelBar()
        {
            DoubleBuffered = true;
            ResizeRedraw = true;
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            Graphics g = e.Graphics;
            g.SmoothingMode = SmoothingMode.AntiAlias;
            g.Clear(BackColor);

            int lo = 500, hi = 2500;
            if (EndA > 0 && EndB > 0)
            {
                lo = Math.Min(EndA, EndB) - 80;
                hi = Math.Max(EndA, EndB) + 80;
            }
            if (Current > 0)
            {
                lo = Math.Min(lo, Current - 40);
                hi = Math.Max(hi, Current + 40);
            }
            float left = 16, right = Width - 16, y = 40;
            Func<int, float> X = delegate(int v) { return left + (v - lo) * (right - left) / (float)(hi - lo); };

            using (Pen p = new Pen(Color.Silver, 3)) g.DrawLine(p, left, y, right, y);
            if (EndA > 0 && EndB > 0)
            {
                float a = X(Math.Min(EndA, EndB)), b = X(Math.Max(EndA, EndB));
                using (Pen p = new Pen(Color.DimGray, 6)) g.DrawLine(p, a, y, b, y);
                using (Pen p = new Pen(Color.Firebrick, 3))
                {
                    g.DrawLine(p, a, y - 11, a, y + 11);
                    g.DrawLine(p, b, y - 11, b, y + 11);
                }
            }
            DrawStation(g, X, Open, "打开", Color.DarkOrange, y);
            DrawStation(g, X, Ready, "就绪", Color.SeaGreen, y);
            DrawStation(g, X, Lock, "锁定", Color.RoyalBlue, y);

            if (Current > 0)
            {
                float c = X(Current);
                PointF[] tri = { new PointF(c, y + 6), new PointF(c - 7, y + 20), new PointF(c + 7, y + 20) };
                g.FillPolygon(Brushes.Black, tri);
                string t = Current + " µs";
                SizeF sz = g.MeasureString(t, Font);
                g.DrawString(t, Font, Brushes.Black, Clamp(c - sz.Width / 2, sz.Width), y + 21);
            }
        }

        void DrawStation(Graphics g, Func<int, float> X, int v, string name, Color col, float y)
        {
            if (v <= 0) return;
            float x = X(v);
            using (SolidBrush br = new SolidBrush(col))
            {
                g.FillEllipse(br, x - 6, y - 6, 12, 12);
                SizeF sz = g.MeasureString(name, Font);
                g.DrawString(name, Font, br, Clamp(x - sz.Width / 2, sz.Width), y - 9 - sz.Height);
            }
        }

        float Clamp(float x, float w)
        {
            return Math.Max(0, Math.Min(Width - w, x));
        }
    }

    class MainForm : Form
    {
        SerialPort port;
        Decoder decoder = Encoding.UTF8.GetDecoder();
        StringBuilder lineBuf = new StringBuilder();
        DateTime lastSend = DateTime.MinValue;

        ComboBox cboPort;
        Button btnConnect;
        Label lblConn, lblPulse, lblStation, lblSpeed, lblCal;
        TravelBar bar;
        TextBox txtLog, txtCmd;
        NumericUpDown numPulse, numCycles;
        List<Control> needPort = new List<Control>();

        Font uiFont = new Font("Microsoft YaHei UI", 10f);
        Font bigFont = new Font("Microsoft YaHei UI", 13f, FontStyle.Bold);

        public MainForm()
        {
            Text = "UDI-1 调试台";
            Font = uiFont;
            Size = new Size(1060, 780);
            MinimumSize = new Size(900, 640);
            StartPosition = FormStartPosition.CenterScreen;
            KeyPreview = true;

            TableLayoutPanel root = new TableLayoutPanel();
            root.Dock = DockStyle.Fill;
            root.ColumnCount = 2;
            root.RowCount = 2;
            root.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute, 515));
            root.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            root.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            root.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
            Controls.Add(root);

            // ---- 顶部：串口 ----
            FlowLayoutPanel top = new FlowLayoutPanel();
            top.AutoSize = true;
            top.Dock = DockStyle.Fill;
            top.Padding = new Padding(4);
            top.Controls.Add(MakeLabel("串口", 0));
            cboPort = new ComboBox();
            cboPort.DropDownStyle = ComboBoxStyle.DropDownList;
            cboPort.Width = 300;
            top.Controls.Add(cboPort);
            Button btnRefresh = new Button();
            btnRefresh.Text = "刷新";
            btnRefresh.AutoSize = true;
            btnRefresh.Click += delegate { RefreshPorts(); };
            top.Controls.Add(btnRefresh);
            btnConnect = new Button();
            btnConnect.Text = "连接";
            btnConnect.Width = 90;
            btnConnect.Height = 30;
            btnConnect.Click += delegate { if (port != null && port.IsOpen) Disconnect(); else Connect(); };
            top.Controls.Add(btnConnect);
            lblConn = MakeLabel("未连接（115200 8N1）", 0);
            lblConn.ForeColor = Color.Gray;
            top.Controls.Add(lblConn);
            root.Controls.Add(top, 0, 0);
            root.SetColumnSpan(top, 2);

            // ---- 左侧：操作 ----
            FlowLayoutPanel left = new FlowLayoutPanel();
            left.Dock = DockStyle.Fill;
            left.FlowDirection = FlowDirection.TopDown;
            left.WrapContents = false;
            left.AutoScroll = true;
            root.Controls.Add(left, 0, 1);

            // 状态
            FlowLayoutPanel gStatus = AddGroup(left, "状态");
            lblStation = MakeLabel("工位：—", 0);
            lblStation.Font = bigFont;
            Break(gStatus, lblStation);
            lblPulse = MakeLabel("当前脉宽：—", 0);
            Break(gStatus, lblPulse);
            lblCal = MakeLabel("标定：—", 0);
            Break(gStatus, lblCal);
            lblSpeed = MakeLabel("速度：—", 0);
            Break(gStatus, lblSpeed);
            bar = new TravelBar();
            bar.Size = new Size(440, 86);
            bar.Font = new Font("Microsoft YaHei UI", 9f);
            bar.BackColor = Color.White;
            Break(gStatus, bar);
            CmdBtn(gStatus, "刷新状态 (p)", "p", 140, 34);
            Btn(gStatus, "切换 慢速/全速 (s)", 170, 34, delegate { SendCmd("s"); });

            // 一键动作
            FlowLayoutPanel gAct = AddGroup(left, "一键动作（转动前手指离开喉部和齿轮）");
            ColorBtn(gAct, "锁定 (l)", "l", Color.RoyalBlue);
            ColorBtn(gAct, "就绪 (r)", "r", Color.SeaGreen);
            Button bo = ColorBtn(gAct, "打开 (o)", "o", Color.DarkOrange);
            gAct.SetFlowBreak(bo, true);
            Button bStop = Btn(gAct, "■  停止输出 (x)    [Esc]", 440, 50, delegate { Stop(); });
            Paint3(bStop, Color.Firebrick);

            // 微调
            FlowLayoutPanel gJog = AddGroup(left, "微调");
            CmdBtn(gJog, "-100", "-100", 66, 34);
            CmdBtn(gJog, "-50", "-50", 66, 34);
            CmdBtn(gJog, "-10", "-", 66, 34);
            CmdBtn(gJog, "+10", "+", 66, 34);
            CmdBtn(gJog, "+50", "+50", 66, 34);
            Button b100 = CmdBtn(gJog, "+100", "+100", 66, 34);
            gJog.SetFlowBreak(b100, true);
            gJog.Controls.Add(MakeLabel("脉宽 µs", 6));
            numPulse = new NumericUpDown();
            numPulse.Minimum = 500;
            numPulse.Maximum = 2500;
            numPulse.Increment = 10;
            numPulse.Value = 1500;
            numPulse.Width = 90;
            numPulse.Margin = new Padding(3, 6, 3, 3);
            gJog.Controls.Add(numPulse);
            needPort.Add(numPulse);
            Btn(gJog, "转到", 80, 34, delegate { SendCmd(((int)numPulse.Value).ToString()); });

            // 标定
            FlowLayoutPanel gCal = AddGroup(left, "标定（拨销刚碰到槽尽头时记）");
            Btn(gCal, "记为锁定端 (L)", 140, 34, delegate
            {
                if (Confirm("把当前位置记为【锁定一侧】的尽头？\n锁舌伸着、手指只能推回一点点的那一头才是锁定一侧。"))
                    SendCmd("L");
            });
            Btn(gCal, "记为打开端 (O)", 140, 34, delegate
            {
                if (Confirm("把当前位置记为【打开一侧】的尽头？\n三个锁舌全部缩进喉部壁的那一头才是打开一侧。"))
                    SendCmd("O");
            });
            Btn(gCal, "清除标定 (!)", 140, 34, delegate
            {
                if (Confirm("清除标定？清除后 l、o 不能用，要重新标定两头。"))
                    SendCmd("!");
            });

            // 测试
            FlowLayoutPanel gTest = AddGroup(left, "测试（要先标定）");
            gTest.Controls.Add(MakeLabel("次数", 6));
            numCycles = new NumericUpDown();
            numCycles.Minimum = 1;
            numCycles.Maximum = 10000;
            numCycles.Value = 20;
            numCycles.Width = 80;
            numCycles.Margin = new Padding(3, 6, 3, 3);
            gTest.Controls.Add(numCycles);
            needPort.Add(numCycles);
            Btn(gTest, "开始动作循环 (c)", 160, 34, delegate { SendCmd("c" + (int)numCycles.Value); });
            Button bAbort = Btn(gTest, "中止循环", 100, 34, delegate { SendCmd("p"); });
            gTest.SetFlowBreak(bAbort, true);
            Btn(gTest, "自动锁定开关 (a)", 160, 34, delegate
            {
                if (Confirm("自动锁定要接到位开关（PB15）。继续？")) SendCmd("a");
            });
            Btn(gTest, "捕获循环 (t)", 140, 34, delegate
            {
                if (Confirm("捕获循环要接到位开关（PB15）：顶进去自动锁定，1 秒后自动打开。继续？")) SendCmd("t");
            });

            // ---- 右侧：日志 ----
            TableLayoutPanel right = new TableLayoutPanel();
            right.Dock = DockStyle.Fill;
            right.RowCount = 2;
            right.ColumnCount = 1;
            right.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
            right.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            root.Controls.Add(right, 1, 1);

            txtLog = new TextBox();
            txtLog.Multiline = true;
            txtLog.ReadOnly = true;
            txtLog.ScrollBars = ScrollBars.Vertical;
            txtLog.Dock = DockStyle.Fill;
            txtLog.BackColor = Color.FromArgb(250, 250, 250);
            txtLog.Font = new Font("Microsoft YaHei UI", 9.5f);
            right.Controls.Add(txtLog, 0, 0);

            FlowLayoutPanel cmdRow = new FlowLayoutPanel();
            cmdRow.AutoSize = true;
            cmdRow.Dock = DockStyle.Fill;
            cmdRow.Controls.Add(MakeLabel("命令", 6));
            txtCmd = new TextBox();
            txtCmd.Width = 220;
            txtCmd.Margin = new Padding(3, 6, 3, 3);
            txtCmd.KeyDown += delegate(object s, KeyEventArgs e)
            {
                if (e.KeyCode == Keys.Enter)
                {
                    e.SuppressKeyPress = true;
                    SendRaw();
                }
            };
            cmdRow.Controls.Add(txtCmd);
            needPort.Add(txtCmd);
            Btn(cmdRow, "发送", 70, 32, delegate { SendRaw(); });
            Button bClear = new Button();
            bClear.Text = "清空日志";
            bClear.Size = new Size(90, 32);
            bClear.Margin = new Padding(3);
            bClear.Click += delegate { txtLog.Clear(); };
            cmdRow.Controls.Add(bClear);
            right.Controls.Add(cmdRow, 0, 1);

            KeyDown += delegate(object s, KeyEventArgs e)
            {
                if (e.KeyCode == Keys.Escape)
                {
                    e.Handled = true;
                    Stop();
                }
            };
            FormClosing += delegate { Disconnect(); };

            SetConnected(false);
            RefreshPorts();
            Log("提示：舵机转动前手指离开喉部和齿轮啮合处；出现吱吱响、卡住、发热，按【停止】或 Esc，然后断开舵机电源。\r\n");
        }

        // ---------- 界面辅助 ----------
        Label MakeLabel(string text, int top)
        {
            Label l = new Label();
            l.Text = text;
            l.AutoSize = true;
            l.Margin = new Padding(3, top > 0 ? top + 2 : 8, 3, 3);
            return l;
        }

        void Break(FlowLayoutPanel f, Control c)
        {
            f.Controls.Add(c);
            f.SetFlowBreak(c, true);
        }

        FlowLayoutPanel AddGroup(FlowLayoutPanel parent, string title)
        {
            GroupBox gb = new GroupBox();
            gb.Text = title;
            gb.AutoSize = true;
            gb.AutoSizeMode = AutoSizeMode.GrowAndShrink;
            gb.MinimumSize = new Size(462, 0);
            gb.Margin = new Padding(6, 4, 6, 4);
            FlowLayoutPanel f = new FlowLayoutPanel();
            f.AutoSize = true;
            f.AutoSizeMode = AutoSizeMode.GrowAndShrink;
            f.WrapContents = true;
            f.MaximumSize = new Size(450, 0);
            f.Location = new Point(6, 24);
            gb.Controls.Add(f);
            parent.Controls.Add(gb);
            return f;
        }

        Button Btn(FlowLayoutPanel f, string text, int w, int h, EventHandler click)
        {
            Button b = new Button();
            b.Text = text;
            b.Size = new Size(w, h);
            b.Margin = new Padding(3);
            b.Click += click;
            f.Controls.Add(b);
            needPort.Add(b);
            return b;
        }

        Button CmdBtn(FlowLayoutPanel f, string text, string cmd, int w, int h)
        {
            return Btn(f, text, w, h, delegate { SendCmd(cmd); });
        }

        Button ColorBtn(FlowLayoutPanel f, string text, string cmd, Color col)
        {
            Button b = CmdBtn(f, text, cmd, 140, 64);
            Paint3(b, col);
            return b;
        }

        // 彩色按钮：不可用时变灰
        void Paint3(Button b, Color col)
        {
            b.ForeColor = Color.White;
            b.FlatStyle = FlatStyle.Flat;
            b.Font = bigFont;
            b.BackColor = b.Enabled ? col : Color.Silver;
            b.EnabledChanged += delegate { b.BackColor = b.Enabled ? col : Color.Silver; };
        }

        bool Confirm(string msg)
        {
            return MessageBox.Show(this, msg, "确认", MessageBoxButtons.OKCancel, MessageBoxIcon.Question) == DialogResult.OK;
        }

        void SetConnected(bool on)
        {
            foreach (Control c in needPort) c.Enabled = on;
            cboPort.Enabled = !on;
            btnConnect.Text = on ? "断开" : "连接";
            lblConn.Text = on ? ("已连接 " + port.PortName + "（115200 8N1）") : "未连接（115200 8N1）";
            lblConn.ForeColor = on ? Color.SeaGreen : Color.Gray;
        }

        void Log(string s)
        {
            if (txtLog.TextLength > 300000) txtLog.Text = txtLog.Text.Substring(150000);
            txtLog.AppendText(s);
        }

        // ---------- 串口 ----------
        void RefreshPorts()
        {
            cboPort.Items.Clear();
            Dictionary<string, string> desc = new Dictionary<string, string>();
            try
            {
                using (ManagementObjectSearcher s = new ManagementObjectSearcher("SELECT Name FROM Win32_PnPEntity WHERE Name LIKE '%(COM%'"))
                {
                    foreach (ManagementObject o in s.Get())
                    {
                        string nm = Convert.ToString(o["Name"]);
                        Match m = Regex.Match(nm, @"\((COM\d+)\)");
                        if (m.Success) desc[m.Groups[1].Value] = nm.Replace("(" + m.Groups[1].Value + ")", "").Trim();
                    }
                }
            }
            catch { }

            List<string> names = new List<string>(SerialPort.GetPortNames());
            names.Sort(delegate(string a, string b)
            {
                int na, nb;
                int.TryParse(a.Replace("COM", ""), out na);
                int.TryParse(b.Replace("COM", ""), out nb);
                return na.CompareTo(nb);
            });
            int pick = -1;
            foreach (string n in names)
            {
                PortItem it = new PortItem();
                it.Name = n;
                it.Desc = desc.ContainsKey(n) ? desc[n] : "";
                int idx = cboPort.Items.Add(it);
                if (pick < 0 && it.Desc.ToUpper().Contains("CH34")) pick = idx;
            }
            if (pick < 0 && cboPort.Items.Count > 0) pick = 0;
            if (pick >= 0) cboPort.SelectedIndex = pick;
        }

        void Connect()
        {
            PortItem it = cboPort.SelectedItem as PortItem;
            if (it == null)
            {
                MessageBox.Show(this, "没有找到串口。检查 CH340 有没有插好，然后点【刷新】。", "串口");
                return;
            }
            try
            {
                port = new SerialPort(it.Name, 115200, Parity.None, 8, StopBits.One);
                port.Handshake = Handshake.None;
                port.DtrEnable = false;
                port.RtsEnable = false;
                port.DataReceived += OnData;
                port.Open();
            }
            catch (Exception ex)
            {
                port = null;
                MessageBox.Show(this, "打不开 " + it.Name + "：" + ex.Message + "\n\n可能被别的程序（串口助手、脚本）占用了。", "串口");
                return;
            }
            decoder.Reset();
            lineBuf.Length = 0;
            SetConnected(true);
            Log("—— 已连接 " + it.Name + " ——\r\n");
            SendCmd("p");
        }

        void Disconnect()
        {
            if (port == null) return;
            try
            {
                port.DataReceived -= OnData;
                if (port.IsOpen) port.Close();
            }
            catch { }
            string name = port.PortName;
            port = null;
            if (!IsDisposed)
            {
                SetConnected(false);
                Log("—— 已断开 " + name + " ——\r\n");
            }
        }

        // 整条命令连同换行一次发出；两条命令之间至少隔 150 ms（固件把 80 ms 停顿当作一条命令结束）
        void SendCmd(string cmd)
        {
            if (port == null || !port.IsOpen)
            {
                Log("（未连接串口）\r\n");
                return;
            }
            double ms = (DateTime.Now - lastSend).TotalMilliseconds;
            if (ms < 150) System.Threading.Thread.Sleep(150 - (int)ms);
            byte[] b = Encoding.UTF8.GetBytes(cmd + "\n");
            try
            {
                port.Write(b, 0, b.Length);
                lastSend = DateTime.Now;
                Log("> " + cmd + "\r\n");
            }
            catch (Exception ex)
            {
                Log("发送失败：" + ex.Message + "\r\n");
                Disconnect();
            }
        }

        void SendRaw()
        {
            string c = txtCmd.Text.Trim();
            if (c.Length == 0) return;
            if ((c == "c" || c.StartsWith("c") && Regex.IsMatch(c, @"^c\d*$")) || c == "t" || c == "a" || c == "!")
            {
                if (!Confirm("确定发送 “" + c + "” ？")) return;
            }
            SendCmd(c);
            txtCmd.SelectAll();
        }

        void Stop()
        {
            // 第一个字符可能只是中止循环，所以发两次 x
            SendCmd("x");
            SendCmd("x");
        }

        void OnData(object sender, SerialDataReceivedEventArgs e)
        {
            try
            {
                SerialPort sp = port;
                if (sp == null || !sp.IsOpen) return;
                int n = sp.BytesToRead;
                if (n <= 0) return;
                byte[] b = new byte[n];
                int got = sp.Read(b, 0, n);
                char[] c = new char[decoder.GetCharCount(b, 0, got)];
                decoder.GetChars(b, 0, got, c, 0);
                string text = new string(c);
                BeginInvoke(new Action<string>(OnText), text);
            }
            catch { }
        }

        void OnText(string text)
        {
            text = text.Replace("\r", "");
            Log(text.Replace("\n", "\r\n"));
            lineBuf.Append(text);
            string all = lineBuf.ToString();
            int nl;
            while ((nl = all.IndexOf('\n')) >= 0)
            {
                ParseLine(all.Substring(0, nl));
                all = all.Substring(nl + 1);
            }
            lineBuf.Length = 0;
            lineBuf.Append(all);
        }

        // ---------- 解析固件输出 ----------
        const string US = @"\s*[µμu]s";

        void ParseLine(string line)
        {
            Match m = Regex.Match(line, @"(?:当前|→)\s*(\d+)" + US + @"[\s，,]*(.*)$");
            if (m.Success)
            {
                SetCurrent(int.Parse(m.Groups[1].Value));
                string st = m.Groups[2].Value.Trim();
                if (st.Length > 0) SetStation(st);
            }
            m = Regex.Match(line, @"已退回到\s*(\d+)" + US);
            if (m.Success) SetCurrent(int.Parse(m.Groups[1].Value));

            m = Regex.Match(line, @"锁定\s*(\d+)" + US + @"[，,]\s*就绪\s*(\d+)" + US + @"[，,]\s*打开\s*(\d+)" + US);
            if (m.Success)
            {
                bar.Lock = int.Parse(m.Groups[1].Value);
                bar.Ready = int.Parse(m.Groups[2].Value);
                bar.Open = int.Parse(m.Groups[3].Value);
                UpdateCal();
            }
            m = Regex.Match(line, @"两头\s*(\d+)\s*/\s*(\d+)");
            if (m.Success)
            {
                bar.EndA = int.Parse(m.Groups[1].Value);
                bar.EndB = int.Parse(m.Groups[2].Value);
                UpdateCal();
            }
            if (line.Contains("未标定") || line.Contains("已清除标定"))
            {
                bar.Lock = bar.Ready = bar.Open = bar.EndA = bar.EndB = -1;
                lblCal.Text = "标定：未标定（只能用就绪 = 1500 µs）";
                lblCal.ForeColor = Color.Firebrick;
                bar.Invalidate();
            }
            m = Regex.Match(line, @"速度：(\S+?)(?:[，,\s]|$)");
            if (m.Success) lblSpeed.Text = "速度：" + m.Groups[1].Value;
            string t = line.Trim();
            if (t.StartsWith("全速")) lblSpeed.Text = "速度：全速";
            if (t.StartsWith("慢速")) lblSpeed.Text = "速度：慢速";

            if (line.Contains("已停止输出脉冲"))
            {
                lblStation.Text = "已停止输出脉冲（数字舵机可能仍在出力，断电才松）";
                lblStation.ForeColor = Color.Firebrick;
            }
            if (line.Contains("动作循环"))
            {
                lblStation.Text = "动作循环中…（点【中止循环】或【停止】）";
                lblStation.ForeColor = Color.DarkMagenta;
            }
            m = Regex.Match(line, @"已完成\s*(\d+)\s*次");
            if (m.Success)
            {
                lblStation.Text = "动作循环中… 已完成 " + m.Groups[1].Value + " 次";
                lblStation.ForeColor = Color.DarkMagenta;
            }
        }

        void SetCurrent(int us)
        {
            bar.Current = us;
            lblPulse.Text = "当前脉宽：" + us + " µs";
            if (us >= 500 && us <= 2500) numPulse.Value = us;
            bar.Invalidate();
        }

        void SetStation(string st)
        {
            lblStation.Text = "工位：" + st;
            if (st.StartsWith("锁定")) lblStation.ForeColor = Color.RoyalBlue;
            else if (st.StartsWith("就绪")) lblStation.ForeColor = Color.SeaGreen;
            else if (st.StartsWith("打开")) lblStation.ForeColor = Color.DarkOrange;
            else lblStation.ForeColor = Color.DimGray;
        }

        void UpdateCal()
        {
            string s = "标定：";
            if (bar.Lock > 0) s += "锁定 " + bar.Lock + " / 就绪 " + bar.Ready + " / 打开 " + bar.Open + " µs";
            if (bar.EndA > 0) s += "\r\n两头硬挡 " + bar.EndA + " / " + bar.EndB + " µs";
            lblCal.Text = s;
            lblCal.ForeColor = SystemColors.ControlText;
            bar.Invalidate();
        }
    }
}
