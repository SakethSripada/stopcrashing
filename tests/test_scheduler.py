import unittest

import context  # noqa: F401
from stopcrashing_lib.machine import CRITICAL, GB, TIGHT, Proc, Sample, family, measure_cores
from stopcrashing_lib.scheduler import JUMP_LIMIT, MAX_PAUSES, Limits, plan
from stopcrashing_lib.store import DONE, FAILED, PAUSED, QUEUED, RUNNING, Job

NOW = 10_000.0
LIMITS = Limits(reserve=2 * GB, cores=8)


def machine(available=12.0, swap_room=50.0, disk=100.0, procs=(), **more):
    return Sample(time=NOW, total=16 * GB, available=int(available * GB), swap_used=0,
                  swap_room=int(swap_room * GB), disk_free=int(disk * GB), disk_total=500 * GB,
                  cores=8, procs={p.pid: p for p in procs}, **more)


def job(number, mem=2.0, cores=2.0, state=QUEUED, now=0.0, **more):
    more.setdefault("submitted", NOW - 5)
    more.setdefault("key", "k")
    return Job(command="x", cwd="/", name=f"job{number}", supervisor=1, supervisor_start="",
               mem=int(mem * GB), cores=cores, source="", id=number, state=state, mem_now=int(now * GB), **more)


def decide(sample, jobs, finished=None, guard=0.0, calm=0.0):
    return plan(sample, jobs, LIMITS, NOW, finished or {}, guard, calm)


def ids(jobs):
    return [j.id for j in jobs]


class Admission(unittest.TestCase):
    def test_packs_jobs_that_fit_together(self):
        result = decide(machine(), [job(1, 4, 2), job(2, 4, 2), job(3, 4, 2)])
        self.assertEqual(ids(result.start), [1, 2])
        self.assertIn("memory", result.waiting[3])

    def test_memory_promised_to_a_running_job_is_not_given_away(self):
        # 10 GB looks free, but the running job has claimed only 1 of its 8.
        result = decide(machine(10), [job(1, 8, state=RUNNING, now=1), job(2, 3)])
        self.assertEqual(result.start, [])
        # Once it holds what it asked for, the free memory really is free.
        result = decide(machine(10), [job(1, 8, state=RUNNING, now=8), job(2, 3)])
        self.assertEqual(ids(result.start), [2])

    def test_a_new_job_on_a_guess_gets_extra_room_until_it_proves_itself(self):
        fresh = job(1, 0.5, 1, RUNNING, now=0.2)
        self.assertEqual(decide(machine(6), [fresh, job(2, 1, 1)]).start, [])
        fresh.active_seconds = 10
        self.assertEqual(ids(decide(machine(6), [fresh, job(2, 1, 1)]).start), [2])

    def test_small_job_passes_a_big_one_that_does_not_fit(self):
        jobs = [job(1, 6, 2, RUNNING, now=6), job(2, 9), job(3, 1, 1)]
        self.assertEqual(ids(decide(machine(6), jobs).start), [3])

    def test_big_job_is_not_passed_forever(self):
        jobs = [job(1, 6, 2, RUNNING, now=6), job(2, 9, submitted=NOW - JUMP_LIMIT - 1), job(3, 1, 1)]
        self.assertEqual(decide(machine(6), jobs).start, [])

    def test_one_gpu_job_at_a_time_while_cpu_work_continues(self):
        jobs = [job(1, 2, 2, gpu=True), job(2, 2, 2, gpu=True), job(3, 2, 2)]
        self.assertEqual(ids(decide(machine(), jobs).start), [1, 3])

    def test_cpu_is_shared_out_and_a_job_that_wants_everything_still_runs(self):
        self.assertEqual(ids(decide(machine(), [job(1, 1, 8), job(2, 1, 8), job(3, 1, 1)]).start), [1, 3])

    def test_measured_cpu_frees_cores_a_job_does_not_use(self):
        idle = job(1, 1, 8, RUNNING, now=1, active_seconds=60.0, core_seconds=60.0, cores_now=1.0)
        self.assertEqual(ids(decide(machine(), [idle, job(2, 1, 6)]).start), [2])

    def test_cpu_used_by_other_programs_counts(self):
        game = Proc(50, 1, 50, "", False, GB, 0, "game", cores=6.0)
        result = decide(machine(procs=[game]), [job(1, 1, 2), job(2, 1, 4)])
        self.assertEqual(ids(result.start), [1])

    def test_locks_and_priority(self):
        jobs = [job(1, locks=["studio"]), job(2, locks=["studio"], priority=1)]
        result = decide(machine(), jobs)
        self.assertEqual(ids(result.start), [2])
        self.assertIn("studio", result.waiting[1])

    def test_dependencies(self):
        self.assertEqual(ids(decide(machine(), [job(2, after=[1])], {1: DONE}).start), [2])
        self.assertEqual(ids(decide(machine(), [job(2, after=[1])], {1: FAILED}).skip), [2])
        result = decide(machine(), [job(1, state=RUNNING, now=2), job(2, after=[1])])
        self.assertIn("job 1", result.waiting[2])

    def test_one_job_at_a_time_when_tight(self):
        result = decide(machine(3, pressure=TIGHT), [job(1, 1), job(2, 1)])
        self.assertEqual(ids(result.start), [1])
        # A small one is fine if its size is known and it stays out of the reserve.
        running = job(1, 1, state=RUNNING, now=1, measured=True)
        self.assertEqual(ids(decide(machine(3, pressure=TIGHT), [running, job(2, 0.5, measured=True)]).start), [2])
        self.assertEqual(decide(machine(3, pressure=TIGHT), [running, job(2, 1.5, measured=True)]).start, [])

    def test_a_job_alone_may_use_swap_but_only_if_swap_has_room(self):
        self.assertEqual(ids(decide(machine(3, swap_room=20), [job(1, 6)]).start), [1])
        result = decide(machine(3, swap_room=0), [job(1, 6)])
        self.assertEqual(result.start, [])
        self.assertIn("6.0 GB", result.waiting[1])

    def test_nothing_starts_on_a_nearly_full_disk(self):
        self.assertEqual(decide(machine(disk=4), [job(1)]).start, [])

    def test_room_held_for_an_app_is_respected(self):
        hold = job(1, 6, 0, RUNNING, now=1, app="RobloxStudio")
        self.assertEqual(ids(decide(machine(10), [hold, job(2, 2), job(3, 2)]).start), [2])

    def test_opening_an_app_never_waits(self):
        busy = [job(1, 6, 8, RUNNING, now=6), job(2, 4, 0, app="Blender")]
        self.assertEqual(ids(decide(machine(0.5, pressure=CRITICAL), busy).start), [2])
        # and jobs that come later leave room for it
        self.assertEqual(ids(decide(machine(7), [job(2, 4, 0, app="Blender"), job(3, 1), job(4, 3)]).start), [2, 3])

    def test_a_different_job_does_not_wait_for_a_long_one_to_end(self):
        render = job(1, 5, 8, RUNNING, now=5, active_seconds=60.0, core_seconds=480.0, cores_now=8.0, key="render")
        check = job(2, 1.5, 8, submitted=NOW - 30)
        self.assertEqual(ids(decide(machine(2.4, pressure=TIGHT), [render, check]).start), [2])
        # but not another of the same batch, nor a third job, nor one that has no room at all
        check.key = "render"
        self.assertEqual(decide(machine(2.4, pressure=TIGHT), [render, check]).start, [])
        check.key = "check"
        third = job(3, 1.5, 8, submitted=NOW - 30, key="other")
        self.assertEqual(ids(decide(machine(12), [render, check, third]).start), [2])
        self.assertEqual(decide(machine(1, pressure=TIGHT), [render, check]).start, [])

    def test_a_long_job_that_stayed_small_does_not_hold_its_first_guess(self):
        encode = job(1, 2, 8, RUNNING, now=0.6, mem_peak=int(0.6 * GB), active_seconds=30.0, key="encode")
        check = job(2, 1.5, 2, submitted=NOW - 30)
        self.assertEqual(ids(decide(machine(2.3, pressure=TIGHT), [encode, check]).start), [2])
        # Without swap there is no cushion for being wrong.
        self.assertEqual(decide(machine(2.3, pressure=TIGHT, swap_room=0), [encode, check]).start, [])

    def test_room_held_for_an_app_shrinks_to_what_it_uses(self):
        hold = job(1, 6, 0, RUNNING, now=1, app="Blender", mem_peak=GB, active_seconds=700.0)
        self.assertEqual(ids(decide(machine(6), [hold, job(2, 3)]).start), [2])


class Guard(unittest.TestCase):
    critical = dict(available=0.5, pressure=CRITICAL)

    def test_newest_job_is_paused_first_and_nothing_starts(self):
        jobs = [job(1, state=RUNNING, now=2), job(2, state=RUNNING, now=2), job(3)]
        result = decide(machine(**self.critical), jobs)
        self.assertEqual([(j.id, why) for j, why in result.pause], [(2, "memory")])
        self.assertEqual(result.start, [])

    def test_low_priority_goes_before_newest(self):
        jobs = [job(1, state=RUNNING, priority=-1), job(2, state=RUNNING)]
        self.assertEqual(decide(machine(**self.critical), jobs).pause[0][0].id, 1)

    def test_gives_each_pause_a_moment_to_work(self):
        jobs = [job(1, state=RUNNING), job(2, state=PAUSED, paused_by="memory")]
        self.assertEqual(decide(machine(**self.critical), jobs, guard=NOW - 1).pause, [])

    def test_without_swap_all_but_the_first_job_pause_at_once(self):
        jobs = [job(i, state=RUNNING, now=1) for i in (1, 2, 3)]
        result = decide(machine(swap_room=0, **self.critical), jobs, guard=NOW)
        self.assertEqual([j.id for j, _ in result.pause], [3, 2])

    def test_stops_the_biggest_only_after_pausing_everything_failed(self):
        jobs = [job(1, state=PAUSED, now=2, paused_by="memory"), job(2, state=PAUSED, now=5, paused_by="memory")]
        self.assertEqual(decide(machine(**self.critical), jobs, guard=NOW - 5).stop, [])
        self.assertEqual(ids(decide(machine(**self.critical), jobs, guard=NOW - 20).stop), [2])
        jobs[1].stop_reason = "memory"
        self.assertEqual(decide(machine(**self.critical), jobs, guard=NOW - 20).stop, [])

    def test_a_job_that_keeps_causing_trouble_is_stopped(self):
        jobs = [job(1, state=RUNNING, now=9, pauses=MAX_PAUSES)]
        self.assertEqual(ids(decide(machine(**self.critical), jobs).stop), [1])

    def test_full_disk_pauses_everything_and_stops_nothing(self):
        jobs = [job(1, state=RUNNING), job(2, state=RUNNING)]
        result = decide(machine(disk=1), jobs)
        self.assertEqual(len(result.pause), 2)
        self.assertEqual(decide(machine(disk=1), [job(1, state=PAUSED, now=5, paused_by="disk")]).stop, [])

    def test_desktop_apps_are_never_touched(self):
        jobs = [job(1, state=RUNNING, now=9, app="Blender")]
        result = decide(machine(**self.critical), jobs)
        self.assertEqual((result.pause, result.stop), ([], []))

    def test_resumes_oldest_first_once_calm(self):
        jobs = [job(1, state=PAUSED, now=2, paused_by="memory"), job(2, state=PAUSED, now=2, paused_by="memory"), job(3)]
        self.assertEqual(decide(machine(), jobs, guard=NOW - 2).resume, [])
        result = decide(machine(), jobs, guard=NOW - 30)
        self.assertEqual(ids(result.resume), [1])
        self.assertEqual(result.start, [])

    def test_job_paused_by_the_user_stays_paused(self):
        self.assertEqual(decide(machine(), [job(1, state=PAUSED, paused_by="user")]).resume, [])


class Processes(unittest.TestCase):
    def test_cpu_use_ignores_rounding_and_spots_reused_pids(self):
        def proc(pid, seconds):
            return Proc(pid, 1, pid, "", False, 0, seconds, "")
        sample = machine(procs=[proc(1, 5468.969999), proc(2, 12.0), proc(3, 1.5)])
        measure_cores(sample, {1: 5468.97, 2: 8.0, 3: 900.0}, NOW - 2)
        self.assertEqual([round(sample.procs[i].cores, 2) for i in (1, 2, 3)], [0, 2, 0.75])

    def test_family_follows_children_and_groups_but_not_strangers(self):
        def proc(pid, ppid, pgid):
            return Proc(pid, ppid, pgid, "", False, 0, 0, "")
        procs = {p.pid: p for p in [
            proc(1, 0, 1), proc(10, 1, 10), proc(11, 10, 10), proc(12, 11, 12),
            proc(13, 1, 10),  # its parent exited, but it is still in the group
            proc(20, 1, 20), proc(21, 20, 20),
        ]}
        self.assertEqual({p.pid for p in family(procs, 10)}, {10, 11, 12, 13})


if __name__ == "__main__":
    unittest.main()
