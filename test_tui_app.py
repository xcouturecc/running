import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from xml.etree import ElementTree

from run_page.tui.app import RunningTUI
from run_page.tui.poster import save_poster


def activity(i, day, indoor=False):
    return dict(
        run_id=i,
        name="",
        distance=5000,
        moving_time="00:25:00",
        type="VirtualRun" if indoor else "Run",
        subtype="treadmill" if indoor else "Run",
        start_date=f"{day} 00:00:00",
        start_date_local=f"{day} 08:00:00",
        location_country=None,
        summary_polyline=None if indoor else "_p~iF~ps|U_ulLnnqC_mqNvxq`@",
        average_heartrate=None,
        elevation_gain=None,
        average_speed=3.33,
        streak=1,
    )


class RunningTUITest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "activities.json"
        self.rows = [
            activity(1, "2025-12-31"),
            activity(2, "2026-01-01", indoor=True),
            activity(3, "2026-01-02"),
            activity(4, "2026-02-01"),
        ]
        self.path.write_text(json.dumps(self.rows))
        self.app = RunningTUI(self.path)

    async def test_year_and_totals(self):
        a = self.app
        async with a.run_test() as p:
            self.assertEqual(a.year, "2026")
            self.assertEqual(a.summary.monthly[:2], [10, 5])
            self.assertEqual(a.summary.previous.total_distance, 5)
            await p.press("left")
            self.assertEqual(a.year, "2025")
            await p.press("right", "a")
            self.assertEqual(a.year, "All")
            self.assertEqual(len(a.run_list.items), 4)
            self.assertEqual(len(a.gallery.items), 3)

    async def test_selection_context_and_replay(self):
        a = self.app
        async with a.run_test(size=(120, 38)) as p:
            await p.press("down")
            self.assertEqual(a.detail.activity.run_id, 3)
            self.assertIs(a.detail.activity, a.route_map.activity)
            self.assertEqual(a.history.context(a.detail.activity).year_km, 10)
            await p.press("f", "space")
            self.assertTrue(a.route_map.expanded)
            self.assertTrue(a.route_map.has_route)
            await p.press("escape")
            self.assertFalse(a.route_map.expanded)

    async def test_views_on_small_screen(self):
        a = self.app
        async with a.run_test(size=(60, 18)) as p:
            for key, view in zip("2341", ["stats", "tracks", "poster", "list"]):
                await p.press(key)
                self.assertEqual(a.view, view)
            await p.press("3", "right", "enter")
            self.assertEqual(a.view, "list")
            self.assertEqual(a.run_list.current.run_id, 3)

    async def test_poster_export(self):
        a = self.app
        async with a.run_test() as p:
            await p.press("4")
            self.assertEqual(len(a.poster.items), 2)
            with patch(
                "run_page.tui.poster.Path", side_effect=self.path.parent.joinpath
            ):
                path = save_poster(a.poster.items, "Runs", "2026")
            self.assertEqual(len(ElementTree.parse(path).findall(".//{*}polyline")), 2)

    async def test_refresh_empty_and_reload(self):
        a = self.app
        async with a.run_test() as p:
            self.path.write_text("[]")
            await p.press("r")
            self.assertIsNone(a.run_list.current)
            self.path.write_text(json.dumps(self.rows))
            await p.press("r", "a")
            self.assertEqual(a.year, "2026")
