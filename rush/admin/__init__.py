# We need to import admin models here so Django picks them up...
from rush.admin import map
from rush.admin.basemap_source.basemap_source import BasemapSourceAdmin
from rush.admin.channel import ChannelAdmin
from rush.admin.filters import ChannelFilter
from rush.admin.icon import IconAdmin
from rush.admin.initiative import InitiativeAdmin, InitiativeTagAdmin
from rush.admin.page import PageAdmin
from rush.admin.question import QuestionAdmin, QuestionSashAdmin
from rush.admin.region import RegionAdmin
from rush.admin.search_term_synonyms import SearchTermSynonymsAdmin
from rush.admin.spreadsheet_database import SpreadsheetDatabaseAdmin
from rush.admin.spreadsheet_database_problem_report import SpreadsheetDatabaseProblemReportAdmin
