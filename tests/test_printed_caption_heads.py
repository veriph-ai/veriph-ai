"""R-PC T2 option (B): the brief's side must be named by a HEAD of the first printed party (before its first comma,
a sovereign's relator, or an office's holder), and the first party's header noise is cleaned.
Pre-registered and amended. Cases: a blind reader's items, each printed side embedded raw in a minimal caption; expected notes
from the reference proto_t2b."""
import pytest

from beacon.checks.citation_existence import _printed_caption_rescue

CASES = [
    pytest.param('Koster v. Harris', 'State of Missouri v. Kamala Harris',
                 'STATE OF MISSOURI EX REL. CHRIS         No. 14-17111\nKOSTER, Attorney General; STATE\nOF NEBRASKA EX REL. JON BRUNING,           D.C. No.\nAttorney General; STATE OF              2:14-cv-00341-\nOKLAHOMA EX REL. E. SCOTT                 KJM-KJN\nPRUITT, Attorney General; STATE OF\nALABAMA EX REL. LUTHER\nSTRANGE, Attorney General;                OPINION\nCOMMONWEALTH OF KENTUCKY EX\nREL. JACK CONWAY, Attorney\nGeneral; TERRY E. BRANSTAD,\nGovernor of State of Iowa,\n               \n                    Plaintiff-Appellant,\n\n                     v.\n\nKAMALA HARRIS\n                    Defendant-Appellee.\n',
                 'STATE OF MISSOURI EX REL. CHRIS KOSTER, Attorney General', id="B-4: relator"),
    pytest.param('James v. Niagara-Wheatfield Cent. Sch. Dist.', 'New York v. Niagara-Wheatfield Central School District',
                 'PEOPLE OF THE STATE OF NEW YORK, BY LETITIA JAMES, ATTORNEY GENERAL\n                    OF THE STATE OF NEW YORK,\n                         \n                    Plaintiff-Appellant,\n\n                     v.\n\nNIAGARA-WHEATFIELD CENTRAL SCHOOL DISTRICT\n                    Defendant-Appellee.\n',
                 'PEOPLE OF THE STATE OF NEW YORK, BY LETITIA JAMES, ATTORNEY GENERAL OF THE STATE OF NEW YORK', id="B-6: relator, ', BY <name>, ATTORNEY GENERAL'"),
    pytest.param('Becerra v. Azar', 'State of California v. Alex Azar, II',
                 'STATE OF CALIFORNIA, by and                No.   19-15974\nthrough Attorney General Xavier Becerra,\n                                           D.C. No. 3:19-cv-01184-EMC\n            \n                    Plaintiff-Appellant,\n\n                     v.\n\nALEX AZAR, II\n                    Defendant-Appellee.\n',
                 'STATE OF CALIFORNIA, by and through Attorney General Xavier Becerra', id="B-14: relator, 'by and through'"),
    pytest.param('Bailey v. China', 'The State of Missouri, ex rel. Eric S. Schmitt v. The Peoples Republic of China',
                 '   State of Missouri, ex rel. Andrew Bailey, in his official capacity as Missouri\n                                 Attorney General\n                    Plaintiff-Appellant,\n\n                     v.\n\nTHE PEOPLES REPUBLIC OF CHINA\n                    Defendant-Appellee.\n',
                 'State of Missouri, ex rel. Andrew Bailey, in his official capacity as Missouri Attorney General', id="B-17: relator, ', ex rel.'"),
    pytest.param('Northville Downs v. Granholm', 'Northville Downs v. Governor of Michigan',
                 'NORTHVILLE DOWNS\n                    Plaintiff-Appellant,\n\n                     v.\n\n                                                  -\n                                                  -\n GOVERNOR OF THE STATE OF MICHIGAN,\n                                                  -\n Jennifer Granholm; MICHIGAN ATTORNEY\n GENERAL, Michael A. Cox; MGM GRAND               -\n                                                  -\n                        \n                    Defendant-Appellee.\n',
                 'GOVERNOR OF THE STATE OF MICHIGAN, Jennifer Granholm', id='B-29: office holder'),
    pytest.param('Jackson v. City of Cleveland', 'Kwame Ajamu v. City of Cleveland',
                 '  RICKY JACKSON (17-3840); KWAME AJAMU, fka                      ┐\n  Ronnie Bridgeman, and WILEY EDWARD BRIDGEMAN                   │\n  (17-3843),                                                     │\n                              \n                    Plaintiff-Appellant,\n\n                     v.\n\nCITY OF CLEVELAND\n                    Defendant-Appellee.\n',
                 'RICKY JACKSON', id='B-2: parenthesised docket cleaned from the note'),
    pytest.param('Dennis v. Kellogg Co.', 'Harry Dennis v. Stephanie Berg',
                 'HARRY DENNIS\n                    Plaintiff-Appellant,\n\n                     v.\n\n                           IEG-WMC\nKELLOGG COMPANY, a Delaware\ncorporation,\n                \n                    Defendant-Appellee.\n',
                 'KELLOGG COMPANY, a Delaware corporation', id='B-20: leading code cleaned from the note'),
    pytest.param('Starnes v. Wallace', 'Ludivina Estrada v. Michael Wallace',
                 '                                 No. 15-41341                        FILED\n                                                              February 24, 2017\n                                                                Lyle W. Cayce\nLEANN STARNES,                                                       Clerk\n                    Plaintiff-Appellant,\n\n                     v.\n\nMICHAEL WALLACE\n                    Defendant-Appellee.\n',
                 'LEANN STARNES', id="B-36: clerk's name (right column) cleaned from the note"),
    pytest.param('Aviles-Wynkoop v. Neal', 'Aviles-Wynkoop v. Robertson',
                 'AVILES-WYNKOOP\n                    Plaintiff-Appellant,\n\n                     v.\n\n                                          Civil Action No. 13-1240 (JDB)\n\n KEIA NEAL et al.,\n\n        \n                    Defendant-Appellee.\n',
                 'KEIA NEAL et al.', id='B-72: Civil Action No. and (JDB) cleaned'),
    pytest.param('Brunotte v. Johnson', 'Brunotte v. Tangherlini',
                 'BRUNOTTE\n                    Plaintiff-Appellant,\n\n                     v.\n\n                                                   1:08-CV-587\n                                                                               (FJS)\nMARTHA N. JOHNSON, Administrator of the\nGeneral Services Administration,\n\n                              \n                    Defendant-Appellee.\n',
                 'MARTHA N. JOHNSON, Administrator of the General Services Administration', id='B-39: (FJS) and the docket line cleaned'),
    pytest.param('Hamama v. Homan', 'Usama Hamama v. Rebecca Adducci',
                 'USAMA HAMAMA\n                    Plaintiff-Appellant,\n\n                     v.\n\n                                           )                   ON APPEAL FROM THE\n                                              )                   UNITED STATES DISTRICT\n THOMAS HOMAN, Acting Director of the U.S. )                      COURT FOR THE EASTERN\n Immigration and Customs Enforcement, et al., )                   DISTRICT OF MICHIGAN\n                                              )\n       \n                    Defendant-Appellee.\n',
                 'THOMAS HOMAN, Acting Director of the U.S. ) Immigration and Customs Enforcement, et al., )', id='B-61: bracket column cleaned'),
    pytest.param('Subsidiaries v. Commissioner', "R.V.I. Guar. Co. v. Comm'r",
                 "R.V.I. GUARANTY CO., LTD. AND SUBSIDIARIES, \n                    Plaintiff-Appellant,\n\n                     v.\n\nCOMM'R\n                    Defendant-Appellee.\n",
                 None, id='B-28: MOVES: the head stops at the first comma'),
    pytest.param('Generation v. City of Seattle', 'Seattle Affiliate of October 22nd Coalition to Stop Police Brutality v. City of Seattle',
                 ' SEATTLE AFFILIATE OF the OCTOBER 22ND COALITION TO STOP POLICE BRUTALITY, REPRESSION AND the CRIMINALIZATION OF A GENERATION, an unincorporated association, \n                    Plaintiff-Appellant,\n\n                     v.\n\nCITY OF SEATTLE\n                    Defendant-Appellee.\n',
                 None, id='B-71: MOVES: the head stops at the first comma'),
]


@pytest.mark.parametrize("asserted, record, head, party", CASES)
def test_t2_first_party_heads(asserted, record, head, party):
    assert _printed_caption_rescue(asserted, record, lambda: [head]) == party
