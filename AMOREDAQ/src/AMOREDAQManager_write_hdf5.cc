#include <algorithm>
#include <cstdlib>
#include <deque>
#include <limits>
#include <filesystem>
#include <string>

#include "ELog.hh"
#include "H5DataWriter.hh"

#include "AMOREHDF5/AMOREEDM.hh"
#include "AMOREHDF5/H5AMOREEvent.hh"
#include "AMORESystem/AMORETCBConf.hh"
#include "AMOREDAQ/AMOREDAQManager.hh"

unsigned long AMOREDAQManager::MinSafeTime() const
{
  unsigned long t = std::numeric_limits<unsigned long>::max();
  for (int i = 0; i < GetNADC(); ++i) t = std::min(t, fSafeTime[i].load(std::memory_order_acquire));
  return t;
}

bool AMOREDAQManager::HasRunningTrigger() const
{
  for (const auto & st : fTrigStatus) {
    if (st == READY || st == RUNNING) return true;
  }
  return false;
}

void AMOREDAQManager::TF_WriteEvent_AMORE()
{
  if (!WaitRunState(fRunStatus, RUNSTATE::kRUNNING, fDoExit)) {
    WARNING("Exited by exit command before starting");
    return;
  }

  std::string first_file = fOutputFilename + ".00000";
  if (OpenNewHDF5File(first_file.c_str()) < 0) {
    ERROR("can't create hdf5 output file %s", first_file.c_str());
    RUNSTATE::SetError(fRunStatus);
    fWriteStatus = PROCSTATE::ERROR;
    return;
  }

  auto * adc0 = fADCList[0].get();
  auto * conf0 = static_cast<AMOREADCConf *>(adc0->GetConfig());
  const int ndp = conf0->RL();

  if (ndp <= 0 || ndp > kH5AMORENDPMAX) {
    ERROR("invalid ndp: %d (max %d)", ndp, kH5AMORENDPMAX);
    RUNSTATE::SetError(fRunStatus);
    fWriteStatus = PROCSTATE::ERROR;
    return;
  }

  // Read coincidence window from TCB config (CW is in samples, convert to ns)
  auto * tcbconf = static_cast<AMORETCBConf *>(fConfigList->FindConfig(ADC::AMORETCB, 0));
  const unsigned long cw = tcbconf ? static_cast<unsigned long>(tcbconf->CW()) * fTimeDelta : 0;
  INFO("Event building with coincidence window: %lu samples = %lu ns",
       tcbconf ? static_cast<unsigned long>(tcbconf->CW()) : 0, cw);

  auto * h5event = new H5AMOREEvent;
  h5event->SetNDP(ndp);
  fH5Event = h5event;

  fHDF5File->SetData(h5event);
  if (!fHDF5File->Open()) {
    delete h5event;
    fH5Event = nullptr;
    ERROR("can't open hdf5 output file %s", fOutputFilename.c_str());
    RUNSTATE::SetError(fRunStatus);
    fWriteStatus = PROCSTATE::ERROR;
    return;
  }

  // Event building, one builder per output group: signal -> /events, pedestal -> /pedestal.
  //
  // Each ADC has its own trigger thread, so crystals of one physical event reach the
  // writer out of order and interleaved with later events. Several events are kept
  // open, sorted by time; an event is closed only when every ADC's trigger thread is
  // past it (MinSafeTime() > start + CW), i.e. no crystal can join it any more.
  struct OpenEvent {
    unsigned long          start{0};
    std::vector<Crystal_t> data;
  };
  struct Builder {
    int                          group;
    ConcurrentDeque<Crystal_t> * queue;
    std::deque<OpenEvent>        open;  // sorted by start
    std::size_t                  nheld{0};
    std::uint64_t                nbuilt{0};
  };
  Builder builders[2] = {{H5AMOREEvent::kSignal, &fTriggeredCrystals, {}},
                         {H5AMOREEvent::kPedestal, &fPedestalCrystals, {}}};

  // Safety valve if an ADC thread stalls: Crystal_t is ~2 MB, so bound what is held.
  constexpr std::size_t kMaxHeldCrystals = 512;
  bool warnedForced = false;

  double perror = 0.0;
  double integral = 0.0;

  fWriteStatus = RUNNING;

  auto writeFront = [&](Builder & b) -> bool {
    OpenEvent & ev = b.open.front();
    EventInfo_t info{};
    info.tnum  = static_cast<unsigned int>(b.nbuilt);
    info.ttime = ev.start;
    info.ttype = (b.group == H5AMOREEvent::kPedestal) ? 1 : 0;  // CUPDAQ: 1 = pedestal
    info.nhit  = static_cast<decltype(info.nhit)>(ev.data.size());

    herr_t status = h5event->AppendEvent(info, ev.data, b.group);
    if (status < 0) {
      ERROR("H5AMOREEvent::AppendEvent failed (%s tnum=%u, nhit=%u)",
            H5AMOREEvent::GroupPath(b.group), info.tnum, info.nhit);
      RUNSTATE::SetError(fRunStatus);
      fWriteStatus = PROCSTATE::ERROR;
      return false;
    }

    ++b.nbuilt;
    {
      std::lock_guard<std::mutex> lock(fMonitorMutex);
      if (b.group == H5AMOREEvent::kSignal) ++fNBuiltEvent;
      else                                  ++fNPedestalEvent;
    }
    b.nheld -= ev.data.size();
    b.open.pop_front();
    return true;
  };

  // Close, in time order, every event no crystal can join any more.
  auto closeReady = [&](Builder & b, unsigned long safe) -> bool {
    while (!b.open.empty()) {
      const bool ready  = b.open.front().start + cw < safe;
      const bool forced = !ready && b.nheld > kMaxHeldCrystals;
      if (!ready && !forced) break;
      if (forced && !warnedForced) {
        WARNING("event builder holds %zu crystals: an ADC trigger thread is lagging, "
                "closing events early (they may be incomplete)", b.nheld);
        warnedForced = true;
      }
      if (!writeFront(b)) return false;
    }
    return true;
  };

  auto addCrystal = [&](Builder & b, Crystal_t && crystal) {
    const unsigned long t = crystal.ttime;
    for (auto & ev : b.open) {
      const unsigned long dt = t > ev.start ? t - ev.start : ev.start - t;
      if (dt > cw) continue;
      // Same crystal and time from another path: merge trigger bits
      for (auto & existing : ev.data) {
        if (existing.id == crystal.id && existing.ttime == crystal.ttime) {
          existing.trgbit |= crystal.trgbit;
          return;
        }
      }
      ev.start = std::min(ev.start, t);  // stays ordered: open events are > CW apart
      ev.data.push_back(std::move(crystal));
      ++b.nheld;
      return;
    }
    auto pos = std::find_if(b.open.begin(), b.open.end(),
                            [t](const OpenEvent & ev) { return ev.start > t; });
    auto it = b.open.insert(pos, OpenEvent{t, {}});
    it->data.reserve(8);
    it->data.push_back(std::move(crystal));
    ++b.nheld;
  };

  bool failed = false;
  while (!failed) {
    if (fDoExit || RUNSTATE::CheckError(fRunStatus)) break;

    if (fDoSplitOutputFile) {
      // Open events carry over to the new file.
      h5event->Flush();
      fSubRunNumber += 1;
      char newname[512];
      std::snprintf(newname, sizeof(newname), "%s.%05d", fOutputFilename.c_str(), fSubRunNumber.load());
      const long prevSize = OpenNewHDF5File(newname);  // returns the closed file's size
      if (prevSize < 0) {
        ERROR("can't create split hdf5 output file %s", newname);
        RUNSTATE::SetError(fRunStatus);
        fWriteStatus = PROCSTATE::ERROR;
        break;
      }
      fTotalWrittenDataSize += static_cast<double>(prevSize);
      fDoSplitOutputFile = false;
    }

    // Read the safe time BEFORE draining: every crystal older than it is already queued.
    const unsigned long safe = MinSafeTime();

    bool gotAny = false;
    for (auto & b : builders) {
      while (auto popped = b.queue->pop_front()) {
        gotAny = true;
        addCrystal(b, std::move(popped.value()));
      }
      if (!closeReady(b, safe)) { failed = true; break; }
    }
    if (failed) break;

    if (!gotAny) {
      // Queues empty — check if all triggers are done
      if (!HasRunningTrigger() && fTriggeredCrystals.size() == 0 && fPedestalCrystals.size() == 0) {
        for (auto & b : builders)  // last open events
          if (!closeReady(b, std::numeric_limits<unsigned long>::max())) failed = true;
        break;
      }
      h5event->Flush();
      ThreadSleep(fWriteSleep, perror, integral, 0);
      continue;
    }

    ThreadSleep(fWriteSleep, perror, integral,
                fTriggeredCrystals.size() + fPedestalCrystals.size());
  }

  if (fHDF5File) {
    h5event->Flush();
    fTotalWrittenDataSize += static_cast<double>(fHDF5File->GetFileSize());
    fHDF5File->Close();
  }

  delete h5event;
  fH5Event = nullptr;

  if (fWriteStatus != PROCSTATE::ERROR) {
    fWriteStatus = ENDED;
  }

  INFO("Writing events ended. Signal events: %lld, pedestal events: %llu", fNBuiltEvent,
       static_cast<unsigned long long>(builders[1].nbuilt));
}

long AMOREDAQManager::OpenNewHDF5File(const char * filename)
{
  long retval = 0;

  std::string filepath(filename);

  std::size_t slash_pos = filepath.find_last_of("/\\");
  std::string bname = (slash_pos == std::string::npos) ? filepath : filepath.substr(slash_pos + 1);

  int subnum = 0;
  std::size_t dot_pos = bname.find_last_of('.');
  if (dot_pos != std::string::npos && dot_pos + 1 < bname.length()) {
    subnum = std::atoi(bname.substr(dot_pos + 1).c_str());
  }

  if (subnum == 0) {
    namespace fs = std::filesystem;
    fs::path parent = fs::path(filename).parent_path();
    if (!parent.empty() && !fs::exists(parent)) {
      fs::create_directories(parent);
      INFO("created output directory %s", parent.c_str());
    }
    fHDF5File = new H5DataWriter(filename, fCompressionLevel);
    fHDF5File->SetSubrun(0);
  }
  else {
    retval = fHDF5File->GetFileSize();
    fHDF5File->Close();
    delete fHDF5File;

    fHDF5File = new H5DataWriter(filename, fCompressionLevel);
    fHDF5File->SetSubrun(subnum);
    fHDF5File->SetData(fH5Event);

    if (!fHDF5File->Open()) {
      ERROR("can't open output file %s", filename);
      return -1;
    }
  }

  INFO("%s opened", filename);
  return retval;
}
