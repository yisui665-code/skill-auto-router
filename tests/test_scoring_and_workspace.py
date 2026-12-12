"""Tests for bilingual scoring, workspace tech-stack awareness, disambiguation, and anti-false-positive guards."""

from __future__ import annotations

import json

from skill_router.indexer import build_global_index
from skill_router.scorer import route_prompt
from skill_router.workspace import detect_workspace_context
from tests.helpers import IsolatedRouterTestCase, write_skill


class TestScoringAndWorkspace(IsolatedRouterTestCase):
    def setUp(self) -> None:
        super().setUp()
        sdir = self.fake_home / ".agents" / "skills"
        write_skill(
            sdir,
            "godot-2d-movement",
            "Godot 4 2D character movement, CharacterBody2D slopes, floor snapping, is_on_floor and coyote time.",
        )
        write_skill(
            sdir,
            "unity-physics",
            "Unity 3D and 2D physics with Rigidbody, CharacterController slopes, raycasts and collision layers.",
        )
        write_skill(
            sdir,
            "60fps-animation",
            "Fix janky CSS animations, layout thrashing, dropped frames, smooth 60fps transform transitions.",
        )
        write_skill(
            sdir,
            "blender-texture-baking",
            "Bake high-to-low normal maps, AO and curvature in Blender Cycles with cage extrusion.",
        )
        (self.fake_data / "aliases.json").write_text(
            json.dumps(
                {
                    "skills": {
                        "godot-2d-movement": {
                            "zh_summary": "Godot 2D 角色移动、斜坡防打滑与物理手感",
                            "triggers": ["斜坡", "打滑", "角色移动"],
                            "strict_triggers": ["godot"],
                        },
                        "unity-physics": {
                            "zh_summary": "Unity 刚体物理、斜坡碰撞与射线检测",
                            "triggers": ["斜坡", "打滑", "刚体"],
                            "strict_triggers": ["unity"],
                        },
                        "blender-texture-baking": {
                            "zh_summary": "Blender 高模烘焙法线与 AO 贴图",
                            "triggers": ["烘焙法线", "高模烘焙"],
                            "strict_triggers": ["blender"],
                        },
                    }
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        build_global_index(force=True)

    def test_bilingual_concept_expansion(self) -> None:
        res = route_prompt("这个页面动画掉帧很卡不流畅，怎么优化到丝滑", use_dedup=False)
        names = [c["name"] for c in res["candidates"]]
        self.assertIn("60fps-animation", names)

    def test_workspace_awareness_disambiguates_godot_vs_unity(self) -> None:
        godot_ws = self.tmp_root / "godot_game"
        godot_ws.mkdir()
        (godot_ws / "project.godot").write_text("[application]\nconfig/name=\"Demo\"\n", encoding="utf-8")

        ctx = detect_workspace_context([str(godot_ws)])
        self.assertIn("godot", ctx["domains"])

        # Without mentioning 'godot' explicitly, Godot workspace should activate godot-2d-movement and NOT unity-physics
        res = route_prompt("角色站在斜坡上老是打滑，角色移动手感不对", cwd=str(godot_ws), use_dedup=False)
        names = [c["name"] for c in res["candidates"]]
        self.assertTrue(names, f"Expected godot-2d-movement, got {res}")
        self.assertEqual(names[0], "godot-2d-movement")
        self.assertNotIn("unity-physics", names)

        # Explicit user mention of Unity even inside a Godot workspace must still respect explicit user intent
        res_explicit = route_prompt("Unity 里刚体在斜坡上打滑怎么解决", cwd=str(godot_ws), use_dedup=False)
        self.assertIn("unity-physics", [c["name"] for c in res_explicit["candidates"]])

    def test_workspace_never_triggers_unrelated_prompt(self) -> None:
        godot_ws = self.tmp_root / "godot_game_fp"
        godot_ws.mkdir()
        (godot_ws / "project.godot").write_text("[application]\n", encoding="utf-8")

        for unrelated in [
            "明天北京天气怎么样？",
            "Python 里 dict 和 list 的区别是什么",
            "帮我把变量 foo 改成 bar",
        ]:
            res = route_prompt(unrelated, cwd=str(godot_ws), use_dedup=False)
            self.assertEqual(res["candidates"], [], f"False positive in Godot workspace for: {unrelated}")

    def test_trivial_and_opt_out_filtering(self) -> None:
        for p in ("好的", "ok", "我选2", "不用 skill，帮我修一下掉帧卡顿", "no-skill fix 60fps animation"):
            res = route_prompt(p, use_dedup=False)
            self.assertTrue(res["skipped"], f"Expected skipped for: {p}")
            self.assertEqual(res["candidates"], [])

    def test_package_json_workspace_detection(self) -> None:
        web_ws = self.tmp_root / "next_app"
        web_ws.mkdir()
        (web_ws / "package.json").write_text(
            json.dumps({"dependencies": {"next": "15.0.0", "three": "0.170.0", "remotion": "4.0.0"}}),
            encoding="utf-8",
        )
        ctx = detect_workspace_context([str(web_ws)])
        self.assertIn("nextjs", ctx["domains"])
        self.assertIn("threejs", ctx["domains"])
        self.assertIn("remotion", ctx["domains"])
