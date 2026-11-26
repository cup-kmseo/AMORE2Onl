#pragma once

#include <atomic>
#include <map>
#include <string>
#include <vector>
#include <yaml-cpp/yaml.h>

#include "AMOREAlgs/TriggerManager.hh"
#include "AMORESystem/AMOREADCConf.hh"
#include "AMORESystem/AMORETCB.hh"
#include "CupDAQManager.hh"
#include "AbsConf.hh"
#include "AbsConfList.hh"
#include "AMOREHDF5/AMOREEDM.hh"
#include "onlconsts.hh"
#include "ConcurrentDeque.hh"

class AMOREDAQManager : public CupDAQManager {
public:
  AMOREDAQManager();
  ~AMOREDAQManager();

  void SetRunNumber(int run);
  void SetDAQID(int id);
  void SetConfigFilename(const char * name);
  void SetOutputFilename(const char * fname);

  void SetDAQTime(int t);
  void SetNEvent(int n);
  void SetCompressionLevel(int level);
  void SetOutputSplitTime(int time);

  void SetVerboseLevel(int level);
  void EnableHistograming();

  bool AddADC(AbsConfList * conflist) override;
  bool PrepareDAQ() override;
  void PrintDAQSummary() override;

  virtual void Run();

private:
  void RC_AMORETCB();
  void RC_AMOREDAQ();

  bool ReadConfig();

  template <typename T>
  void FillConfigArray(YAML::Node node, int nch, std::function<void(int, T)> setter,
                       bool inc = false);

  void ReadConfigTCB(YAML::Node ymlnode);
  void ReadConfigADC(YAML::Node ymlnode);
  void ReadConfigTrgCond(YAML::Node tnode, AMOREADCConf * conf);
  void ReadConfigDAQ(YAML::Node ymlnode);

  void LaunchDAQServers();

  bool HasRunningTrigger() const;
  bool MeasurePedestal();
  void TF_ReadData_AMORE();
  void TF_StreamData();
  void TF_SWTrigger(int n);
  void TF_WriteEvent_AMORE();
  void TF_WriteStream_AMORE();

  long OpenNewHDF5File(const char * fname) override;

private:
  AMORETCB & fTCB;

  TriggerManager fTriggerManager;
  ConcurrentDeque<Crystal_t> fTriggeredCrystals;  // signal path -> /events
  ConcurrentDeque<Crystal_t> fPedestalCrystals;   // pedestal path -> /pedestal

  PROCSTATE fStreamStatus;
  PROCSTATE fTrigStatus[AMORE::kNADCAMOREADC];

  // Per ADC: every crystal its trigger thread queues from now on has ttime >= this.
  // ULONG_MAX once the thread has ended. Read by the event builder.
  std::atomic<unsigned long> fSafeTime[AMORE::kNADCAMOREADC]; //!
  unsigned long MinSafeTime() const;

  // Built pedestal events (signal events: CupDAQManager::fNBuiltEvent). Guarded by fMonitorMutex.
  unsigned long fNPedestalEvent{0};

  unsigned long fTimeDelta;

  bool fContinuousMode{false};

  // per-daqserver output paths (keyed by DAQ ID), populated from YAML DAQ.Output
  std::map<int, std::string> fDAQOutputs;

  ClassDef(AMOREDAQManager, 0)
};

inline void AMOREDAQManager::SetRunNumber(int run) { fRunNumber = run; }

inline void AMOREDAQManager::SetDAQID(int id) { fDAQID = id; }

inline void AMOREDAQManager::SetConfigFilename(const char * name) { fConfigFilename = name; }

inline void AMOREDAQManager::SetOutputFilename(const char * fname) { fOutputFilename = fname; }

inline void AMOREDAQManager::SetDAQTime(int t) { fSetDAQTime = t; }

inline void AMOREDAQManager::SetNEvent(int n) { fSetNEvent = n; }

inline void AMOREDAQManager::SetCompressionLevel(int level) { fCompressionLevel = level; }

inline void AMOREDAQManager::SetOutputSplitTime(int time) { fOutputSplitTime = time; }

inline void AMOREDAQManager::SetVerboseLevel(int level) { fVerboseLevel = level; }

inline void AMOREDAQManager::EnableHistograming() { fDoHistograming = true; }
