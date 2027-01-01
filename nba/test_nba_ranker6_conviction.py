import copy,datetime as dt,json,unittest
from nba.nba_parallel_shadow_live import utc
from nba.nba_ranker6_conviction import select,status_map,rank6_from_rank5,POLICY
from nba.nba_sports_game_odds_adapter import normalize
from nba.nba_ranker5_excess import market_quote,candidate

def z(pid,market='points',p=.68,play=.95,base=.50,kind='AUTHORIZED_NO_VIG_MARKET'):
    return dict(pid=pid,market=market,p_hit_if_play=p,p_play=play,p_base_if_play=base,side='OVER',
                uncertainty_proxy_conditional=.01,baseline=dict(baseline_kind=kind))
class Contract(unittest.TestCase):
    def test_gates(self):
        rows=[z('1',p=.8),z('1','rebounds',.79),z('2',p=.78),z('3',p=.77),z('4','assists',.65),
              z('5','rebounds',.64),z('6','rebounds',.61),z('7','rebounds',.99,.89),z('8','rebounds',.99)]
        status={str(i):'AVAILABLE' for i in range(1,9)};status['8']='QUESTIONABLE'
        self.assertEqual([x['pid'] for x in select(rows,status)],['1','2','4','5'])
    def test_priced(self):
        rows=[z('1',base=.66),z('2',base=.39),z('3',base=.65,p=.64),z('4',kind='EMPIRICAL'),z('5',base=.60)]
        self.assertEqual([x['pid'] for x in select(rows,{str(i):'AVAILABLE' for i in range(1,6)},True)],['5'])
    def test_status(self):
        rows=[dict(team='A',player='John Test',pid='1'),dict(team='B',player='Joe Test',pid='2')]
        r={'source_report':{'reports':[dict(matchup='AAA@BBB',team_abbr='AAA',normalized_player='john test',status='OUT')]}}
        from nba.nba_v5_official_injuries import norm
        r['source_report']['reports'][0]['normalized_player']=norm('John Test')
        self.assertEqual(status_map(rows,r,{'A':'AAA','B':'BBB'}),{'1':'OUT','2':'UNLISTED_NOT_CERTIFIED'})
    def fixture(self):
        tip='2027-01-02T23:00:00Z';when='2027-01-02T22:50:00Z'
        parent={'game_id':'g','tipoff_utc':tip}
        row=dict(pid='123',market='points',threshold=10,estimated_p_active=.95,factorized=.65,uncertainty_proxy=.01,player='Example',team='A')
        cross={'g':dict(event_id='SGO-G',home_team_id='A',away_team_id='B',players={'123':'SGO_P'},identity_evidence_sha256='a'*64)}
        e=dict(eventID='SGO-G',leagueID='NBA',type='match',status=dict(started=False,ended=False,startsAt=tip),teams={'home':{'teamID':'A'},'away':{'teamID':'B'}},odds={})
        for side in ('over','under'):
            e['odds'][f'points-SGO_P-game-ou-{side}']=dict(statID='points',statEntityID='SGO_P',periodID='game',betTypeID='ou',sideID=side,started=False,ended=False,byBookmaker={'draftkings':dict(odds='-110',overUnder='9.5',lastUpdatedAt=when,available=True)})
        return parent,row,cross,e
    def normalize(self,parent,row,cross,e,auth='synthetic',allowed={'synthetic'}):
        return normalize(json.dumps(dict(success=True,data=[e])).encode(),parent,row,cross,'draftkings',utc('2027-01-02T22:51:00Z'),utc('2027-01-02T22:52:00Z'),auth,allowed)
    def test_exact(self):
        parent,row,cross,e=self.fixture()
        q=self.normalize(parent,row,cross,e);self.assertIsNotNone(q)
        b=market_quote(q,row,parent,utc('2027-01-02T22:52:00Z'),{'synthetic'})
        self.assertAlmostEqual(b['p_base_over'],.5); self.assertEqual(len(candidate(row,b)),2)
        self.assertIsNone(self.normalize(parent,row,cross,e,allowed=set()))
        k='points-SGO_P-game-ou-under'
        for field,val in [('overUnder','10.5'),('lastUpdatedAt','2027-01-02T22:15:00Z'),('available',False),('lastUpdatedAt','2027-01-02T22:53:00Z')]:
            bad=copy.deepcopy(e);bad['odds'][k]['byBookmaker']['draftkings'][field]=val
            self.assertIsNone(self.normalize(parent,row,cross,bad),field)
        bad=copy.deepcopy(e);bad['odds'][k]['byBookmaker']['other']=bad['odds'][k]['byBookmaker'].pop('draftkings')
        self.assertIsNone(self.normalize(parent,row,cross,bad))
        bad=copy.deepcopy(e);bad['status']['started']=True
        self.assertIsNone(self.normalize(parent,row,cross,bad))
        bad=copy.deepcopy(e);bad['teams']['home']['teamID']='X'
        self.assertIsNone(self.normalize(parent,row,cross,bad))
        bad=copy.deepcopy(e);bad['odds'][k]['statEntityID']='WRONG'
        self.assertIsNone(self.normalize(parent,row,cross,bad))
    def test_alt(self):
        parent,row,cross,e=self.fixture()
        for side in ('over','under'):
            q=e['odds'][f'points-SGO_P-game-ou-{side}']['byBookmaker']['draftkings'];q['altLines']=[dict(q)];q['overUnder']='10.5'
        self.assertIsNotNone(self.normalize(parent,row,cross,e))
if __name__=='__main__':unittest.main()
