import unittest

import brain
import comfort
import purpose
import test_tiktok_world as phone
import test_comfort as fit


class Rest(unittest.TestCase):
    setUp=phone.TikTokWorld.setUp
    screen=phone.TikTokWorld.screen

    def prepare(self,energy):
        w=self.w
        w.s.update(energy=energy,portrait=True,phoneHeld=True,
                   purpose=dict(purpose.fresh(),phase='act',goal='Browse',next='phone'),
                   phoneTask=brain.tasks.fresh(self.now,'Browse'))
        w.s.setdefault('hair','HairLoose')
        w.s.setdefault('makeup','none')
        return w

    def test_energy_never_selects_or_restricts_posture(self):
        w=self.prepare(1)
        choices=w.choices(self.now)
        for energy in (0,.01,.14,.3,.6,1):
            w.s['energy']=energy
            w.tick(self.now)
            brain.comfort_turn(self.service,self.now)
            self.assertEqual(w.choices(self.now),choices)
            self.assertEqual(w.s['posture'],'standing')
            self.assertIsNone(w.s['activity'])
            self.assertEqual(w.s['purpose']['next'],'phone')
            self.assertEqual(w.observe(self.now)['energySense']['fraction'],energy)
        self.service.cycle.record.assert_not_called()

    def test_recovery_during_voluntary_rest(self):
        w=self.prepare(.5)
        for step,posture in [('sit','sitting'),('lie','lying')]:
            w.begin(dict(action=step),self.now)
            self.now+=int(w.s['activity']['duration'])+1
            w.tick(self.now)
            self.assertEqual(w.s['posture'],posture)
            self.screen(*phone.video())
            self.assertIn('phone',w.choices(self.now))
            self.assertTrue(w.s['phoneHeld'])
            start=w.s['energy']
            self.now+=60
            w.tick(self.now)
            self.assertGreater(w.s['energy'],start)
            self.assertGreater(w.observe(self.now)['energySense']['changePerHour'],0)
        self.assertGreater(comfort.energy_rate('sitting','phone'),0)
        self.assertGreater(comfort.energy_rate('lying','phone'),comfort.energy_rate('sitting','phone'))
        self.assertGreater(comfort.energy_rate('lying','sleep'),comfort.energy_rate('lying','phone'))
        self.assertLess(comfort.energy_rate('standing','phone'),0)
        self.screen(*phone.video())
        w.inbox('New message','rest-case',self.now)
        self.assertIn('read',w.choices(self.now))

    def test_feed_swipe_while_reclining_at_zero_energy(self):
        w=self.prepare(0)
        w.s.update(posture='lying',phoneTask=None)
        phone.TikTokWorld.start(self,'browse',count=2)
        phone.TikTokWorld.run_step(self,'swipe')
        self.assertEqual(w.s['posture'],'lying')
        self.assertTrue(w.s['phoneHeld'])
        self.assertGreater(w.s['energy'],0)


class RelaxedFit(unittest.TestCase):
    setUp=fit.Comfort.setUp
    open=fit.Comfort.open
    sense=fit.Comfort.sense
    sustained=fit.Comfort.sustained
    attempt=fit.Comfort.attempt

    def test_focus_keeps_sensing_and_spaces_corrections(self):
        self.w.s['purpose']=dict(purpose.fresh(),phase='act',next='phone')
        self.sustained(left_strap=[-14,0])
        self.assertIn('left_strap',self.w.fit.observe(self.w.s,self.now)['shifted'])
        self.assertFalse(self.attempt())
        self.sustained(left_strap=[-27,0])
        self.assertTrue(self.attempt())
        self.w.fit.cancel(self.now)
        self.sustained(right_strap=[-27,0])
        self.assertFalse(self.attempt())
        self.now+=61
        self.sustained(right_strap=[-27,0])
        self.assertTrue(self.attempt())
