import sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"prompts"))
from render import group_speaker_ranking

def msg(uid,n,t,kind="member"):
    return dict(sender_username=uid,sender=n,timestamp=t,sender_type=kind)

class RankingTests(unittest.TestCase):
    def test_rank_sort_ties_and_separate_self(self):
        data=[msg(str(i),f"成员{i}",i+j*20) for i in range(12) for j in range(2)]
        data.append(msg("me","随便",1,"self"))
        data.append(msg("12","系统",0,"system"))
        result=group_speaker_ranking(list(reversed(data)))
        rows=result["group_speaker_ranking"]
        self.assertEqual([q["rank"] for q in rows],list(range(1,11)))
        self.assertEqual([q["avatar_username"] for q in rows],list(map(str,range(10))))
        self.assertEqual(result["self_rank_outside_top"]["rank"],13)
        self.assertEqual(result["self_rank_outside_top"]["name"],"我")

    def test_names_are_not_identity_and_no_fake_ranks(self):
        data=[msg("a","同名",1),msg("b","同名",2),msg("a","改名",3)]
        rows=group_speaker_ranking(data)["group_speaker_ranking"]
        self.assertEqual([(r["name"],r["count"]) for r in rows],[("改名",2),("同名",1)])

    def test_self_on_podium_has_no_extra_row(self):
        d=group_speaker_ranking([msg("me","我本人",2,"self")])
        self.assertEqual(d["group_speaker_ranking"][0]["rank"],1)
        self.assertIsNone(d["self_rank_outside_top"])

if __name__=="__main__":
    unittest.main()
