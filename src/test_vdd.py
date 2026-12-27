"""No device changes or UAC. Simulated device rows and mocked process boundary."""
import sys
import unittest
from unittest.mock import patch
import vdd

ID = r"ROOT\DISPLAY\0001"


class NativeTests(unittest.TestCase):
    good=([r"Root\MttVDD"],ID,"Virtual Display Driver",8,0)
    disabled=([r"ROOT\MTTVDD"],ID,"Virtual Display Driver",0x400,22)
    other=([r"Root\tdIdd"],ID+"2","ToDesk",8,0)

    def test_native_no_shell(self):
        with patch.object(vdd,"_powershell") as shell, patch.object(vdd,"_present_displays",
                side_effect=[[self.other,self.good],[self.disabled]]):
            self.assertIn("已启用",vdd.inspect_device())
            self.assertIn("已禁用",vdd.inspect_device())
            shell.assert_not_called()

    def test_reject_ambiguous_or_faulted_without_fallback(self):
        mixed=([r"Root\MttVDD",r"Root\tdIdd"],ID,"Virtual",8,0)
        for rows,code in [([self.other],10),([self.good,self.disabled],11),([mixed],12),
                          ([(self.good[0],ID,"ToDesk",8,0)],12),
                          ([(self.good[0],ID,"Virtual",0,0)],13),
                          ([(self.good[0],ID,"Virtual",8,31)],13),
                          ([(self.good[0],ID,"Virtual",0x408,0)],13)]:
            with patch.object(vdd,"_present_displays",return_value=rows),patch.object(vdd,"_powershell") as shell:
                with self.assertRaises(vdd.Error) as exc:vdd.toggle()
                self.assertEqual(str(exc.exception),vdd._ERRORS[code])
                shell.assert_not_called()

    def test_toggle_checks_native_again(self):
        for before,after,verb in [(self.good,self.disabled,"Disable"),(self.disabled,self.good,"Enable")]:
            with patch.object(vdd,"_present_displays",side_effect=[[before],[after]]) as native, \
                 patch.object(vdd,"_powershell",return_value="") as shell:
                vdd.toggle()
                self.assertEqual(native.call_count,2)
                self.assertEqual(shell.call_count,1)
                self.assertIn(verb+"-PnpDevice -InstanceId",shell.call_args.args[0])


class VddTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(vdd,"_present_displays",side_effect=OSError("unavailable")))

    def test_read_only(self):
        with patch.object(vdd, "_powershell", return_value="Disabled|"+ID) as fake:
            self.assertIn("已禁用", vdd.inspect_device())
            self.assertEqual(fake.call_count, 1)
            script = fake.call_args.args[0]
            self.assertIn("Root\\MttVDD", script)
            for word in ("Enable-PnpDevice", "Disable-PnpDevice", "RunAs", "Start-Process"):
                self.assertNotIn(word, script)

    def test_enable_disable(self):
        for before, after, text, verb in [
            ("Disabled","Enabled","已启用","Enable-PnpDevice"),
            ("Enabled","Disabled","已禁用","Disable-PnpDevice")
        ]:
            with patch.object(vdd, "_powershell", side_effect=[before+"|"+ID, "", after+"|"+ID]) as fake:
                self.assertIn(text, vdd.toggle())
                self.assertEqual(fake.call_count, 3)
                script = fake.call_args_list[1].args[0]
                self.assertIn("-Verb RunAs", script)
                self.assertIn(ID, script)
                self.assertIn("Root\\MttVDD", script)
                self.assertIn("ToDesk", script)
                self.assertIn(verb+" -InstanceId", script)
                self.assertNotIn("Bypass", script)
                self.assertLess(script.index("$d.State -ne"), script.index(verb))
                self.assertGreater(script.index("$after=Read-FlowDeckVdd"), script.index(verb))

    def test_refuse_unknown_or_unsafe(self):
        for result in ("", "Broken|"+ID, "Enabled|bad';", "Disabled|a*", "Disabled|a\nb",
                       vdd.Error("多设备")):
            with patch.object(vdd, "_powershell", side_effect=[result]) as fake:
                with self.assertRaises(vdd.Error):
                    vdd.toggle()
                self.assertEqual(fake.call_count, 1)

    def test_cancel_and_stale(self):
        for rows in [
            ["Disabled|"+ID,vdd.Error("取消")],
            ["Disabled|"+ID,"","Disabled|"+ID],
            ["Disabled|"+ID,"","Enabled|"+ID+"2"],
        ]:
            with patch.object(vdd,"_powershell",side_effect=rows) as fake:
                with self.assertRaises(vdd.Error):
                    vdd.toggle()
                self.assertEqual(fake.call_count,len(rows))

    def test_double_click(self):
        with vdd._GATE,patch.object(vdd,"_powershell") as fake:
            with self.assertRaises(vdd.Error):
                vdd.toggle()
            fake.assert_not_called()

    @unittest.skipUnless(sys.platform=="win32","Windows PowerShell syntax")
    def test_guard_with_fake_rows(self):
        # Replace the query itself. Never evaluate the elevation command in this test.
        stub = "$rows=@(Get-WmiObject -Class Win32_PnPEntity -Filter 'PNPClass=''Display''' -ErrorAction Stop)"
        self.assertIn(stub, vdd._READ)
        good = r"""[pscustomobject]@{PNPClass='Display'; HardwareID=@('Root\MttVDD'); Name='Virtual Display Driver'; DeviceID='ROOT\DISPLAY\0001';Present=$true;ConfigManagerErrorCode=22;Status='Error'}"""
        other = good.replace("MttVDD","Other")
        for rows, expected in [(good,"Disabled|"+ID),
                (other,vdd._ERRORS[10]), (good+","+good,vdd._ERRORS[11]),
                (good.replace("Virtual","ToDesk"),vdd._ERRORS[12]),
                (good.replace("MttVDD'","MttVDD','Root\\tdIdd'"),vdd._ERRORS[12]),
                (good.replace("=22","=31"),vdd._ERRORS[13]),
                (good.replace("=22","=0").replace("'Error'","'OK'"),"Enabled|"+ID)]:
            script = vdd._READ.replace(stub,"$rows=@("+rows+")")
            self.assertNotIn("Get-WmiObject", script)
            try:
                value = vdd._powershell(script,10)
            except vdd.Error as e:
                value = str(e)
            self.assertEqual(value, expected)


if __name__ == "__main__":
    unittest.main()
